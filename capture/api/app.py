"""Stdlib WSGI app: routes HTTP requests to the service layer and serves the
dashboard. No web framework — the routing here is small and explicit on purpose.

make_app() returns a WSGI callable. The DB connection factory and the optional
API key are injected, so tests drive it with a fake connection and no network.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from typing import Any, Callable
from urllib.parse import parse_qs, unquote

from .. import db
from . import service
from .capabilities import CAPABILITIES_HTML
from .dashboard import DASHBOARD_HTML


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"not JSON-serializable: {type(value).__name__}")


def _dumps(payload: Any) -> bytes:
    return json.dumps(payload, default=_json_default, ensure_ascii=False).encode("utf-8")


class _Response(Exception):
    """Raised to short-circuit request handling with a status + body."""

    def __init__(self, status: str, body: bytes, content_type: str) -> None:
        self.status = status
        self.body = body
        self.content_type = content_type


def _json_response(payload: Any, status: str = "200 OK") -> _Response:
    return _Response(status, _dumps(payload), "application/json; charset=utf-8")


def _error(status: str, message: str) -> _Response:
    return _Response(status, _dumps({"error": message}), "application/json; charset=utf-8")


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def make_app(
    connect: Callable[[], Any] = db.get_connection,
    api_key: str | None = None,
) -> Callable[[dict, Callable], list[bytes]]:
    """Build the WSGI app.

    connect: a context-manager factory yielding a DB connection (defaults to the
             real pool-less connection in capture.db).
    api_key: if set (or env API_KEY is set), every /api/* request must send a
             matching `X-API-Key` header. A deliberate placeholder for the real
             per-tenant auth layer that step 5's auth/billing work will replace.
    """
    # Docker Compose supplies an empty string for an unset ${API_KEY:-}; that
    # means authentication is disabled, the same as no environment variable.
    key = api_key if api_key is not None else (os.environ.get("API_KEY") or None)

    def _connect_source(source: str):
        """Support the real source-aware factory and the legacy no-arg test fake."""
        try:
            return connect(source)
        except TypeError:
            return connect()

    def _executive_summary() -> dict[str, Any]:
        summaries = []
        for source in ("kalshi", "polymarket"):
            with _connect_source(source) as conn:
                summaries.append(service.summary(conn, source))
        return {
            "sources": summaries,
            "detections_by_classification": [
                item for summary in summaries for item in summary["detections_by_classification"]
            ],
            "evidence_packages_total": sum(summary["evidence_packages_total"] for summary in summaries),
            "raw_snapshots": [item for summary in summaries for item in summary["raw_snapshots"]],
            "last_runs": [item for summary in summaries for item in summary["last_runs"]],
            "database_size_bytes": sum(summary["database_size_bytes"] for summary in summaries),
            "generated_at": max(summary["generated_at"] for summary in summaries),
        }

    def _source_from_params(params: dict[str, list[str]]) -> str | None:
        source = _first(params, "source")
        if source is None:
            return None
        return source if source in ("kalshi", "polymarket") else ""

    def _list_page(sources, listing, params, time_field):
        limit = service._clamp_limit(_int(_first(params, "limit")))
        offset = service._clamp_offset(_int(_first(params, "offset")))
        filters = {"jurisdiction": _first(params, "jurisdiction"), "classification": _first(params, "classification")}
        if len(sources) == 1:
            with _connect_source(sources[0]) as conn:
                page = listing(conn, **filters, limit=limit, offset=offset)
            items = page["items"]
        else:
            items = []
            needed = offset + limit
            for source in sources:
                source_items = []
                with _connect_source(source) as conn:
                    while len(source_items) < needed:
                        take = min(service.MAX_LIMIT, needed - len(source_items))
                        page = listing(conn, **filters, limit=take, offset=len(source_items))
                        chunk = page["items"]
                        source_items.extend(chunk)
                        if len(chunk) < take:
                            break
                items.extend(source_items)
            if time_field == "detected_at":
                items.sort(key=lambda item: (item[time_field], item["source"], item["market_id"], item["jurisdiction"]), reverse=True)
            else:
                items.sort(key=lambda item: (item[time_field], item["source"], item["id"]), reverse=True)
            items = items[offset:offset + limit]
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    def _route(path: str, params: dict[str, list[str]]) -> _Response:
        segments = [unquote(s) for s in path.strip("/").split("/") if s]

        # Dashboard + health are unauthenticated.
        if not segments:
            return _Response("200 OK", DASHBOARD_HTML.encode("utf-8"), "text/html; charset=utf-8")
        if segments == ["data-capabilities"]:
            return _Response("200 OK", CAPABILITIES_HTML.encode("utf-8"), "text/html; charset=utf-8")
        if segments == ["health"]:
            return _json_response({"status": "ok"})

        if segments[0] != "api":
            return _error("404 Not Found", "unknown path")

        if key is not None and params.get("_header_api_key", [None])[0] != key:
            return _error("401 Unauthorized", "missing or invalid X-API-Key")

        rest = segments[1:]
        first = rest[0] if rest else None

        if rest == ["summary"]:
            return _json_response(_executive_summary())

        if len(rest) == 3 and rest[0] == "observability" and rest[2] == "endpoints":
            source = rest[1]
            if source not in ("kalshi", "polymarket"):
                return _error("400 Bad Request", "source must be kalshi or polymarket")
            with _connect_source(source) as conn:
                return _json_response(service.endpoint_observability(
                    conn, source, hours=_int(_first(params, "hours")),
                ))

        if len(rest) == 3 and rest[0] == "observability" and rest[2] == "contracts":
            source = rest[1]
            if source not in ("kalshi", "polymarket"):
                return _error("400 Bad Request", "source must be kalshi or polymarket")
            with _connect_source(source) as conn:
                return _json_response(service.contract_observability(conn, source))

        requested_source = _source_from_params(params)
        if requested_source == "":
            return _error("400 Bad Request", "source must be kalshi or polymarket")
        sources = (requested_source,) if requested_source else ("kalshi", "polymarket")

        if first == "detections":
            if len(rest) == 1:
                return _json_response(_list_page(sources, service.list_detections, params, "detected_at"))
            if len(rest) == 3:  # /api/detections/<source>/<market_id>
                source = "kalshi" if rest[1].startswith("kalshi_") else "polymarket" if rest[1].startswith("polymarket_") else None
                if source is None:
                    return _error("400 Bad Request", "unknown detection source")
                with _connect_source(source) as conn:
                    result = service.get_detection(conn, rest[1], rest[2])
                    if result is None:
                        return _error("404 Not Found", "no detection for that market")
                    return _json_response(result)

        if first == "evidence":
            if len(rest) == 1:
                return _json_response(_list_page(sources, service.list_evidence, params, "generated_at"))
            if len(rest) == 3:  # /api/evidence/<source>/<id>
                source = rest[1]
                if source not in ("kalshi", "polymarket"):
                    return _error("400 Bad Request", "source must be kalshi or polymarket")
                pkg_id = _int(rest[2])
                if pkg_id is None:
                    return _error("400 Bad Request", "evidence id must be an integer")
                with _connect_source(source) as conn:
                    pkg = service.get_evidence(conn, pkg_id)
                    if pkg is None:
                        return _error("404 Not Found", "no evidence package with that id")
                    return _json_response(pkg)
            if len(rest) == 2:  # legacy shape is ambiguous across source databases
                if _int(rest[1]) is None:
                    return _error("400 Bad Request", "evidence id must be an integer")
                return _error("400 Bad Request", "evidence source must be kalshi or polymarket")

        return _error("404 Not Found", "unknown path")

    def app(environ: dict, start_response: Callable) -> list[bytes]:
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        params = parse_qs(environ.get("QUERY_STRING", ""))
        # Fold the API-key header into params so _route stays a pure (path, params)
        # function that tests can call without a full WSGI environ.
        header_key = environ.get("HTTP_X_API_KEY")
        params.pop("_header_api_key", None)
        if header_key is not None:
            params["_header_api_key"] = [header_key]

        try:
            if method not in ("GET", "HEAD"):
                resp = _error("405 Method Not Allowed", f"{method} not supported")
            else:
                resp = _route(path, params)
        except _Response as short_circuit:  # pragma: no cover - defensive
            resp = short_circuit
        except Exception:  # noqa: BLE001 - do not leak operational detail
            # Do not expose DB connection strings, SQL, or other operational
            # detail to the public read API.
            resp = _error("500 Internal Server Error", "internal server error")

        start_response(resp.status, [
            ("Content-Type", resp.content_type),
            ("Content-Length", str(len(resp.body))),
        ])
        if method == "HEAD":
            return [b""]
        return [resp.body]

    return app


def _first(params: dict[str, list[str]], name: str) -> str | None:
    values = params.get(name)
    return values[0] if values else None
