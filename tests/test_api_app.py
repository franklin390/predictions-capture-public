"""Black-box tests for the WSGI routes. No real web server or Postgres needed."""
from __future__ import annotations

import json

from capture.api import app as api_app


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None


def _call(application, path="/", query="", method="GET", api_key=None):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query}
    if api_key is not None:
        environ["HTTP_X_API_KEY"] = api_key
    body = b"".join(application(environ, start_response))
    return captured, body


def test_health_and_dashboard_do_not_need_database_or_key():
    application = api_app.make_app(connect=lambda: (_ for _ in ()).throw(AssertionError("no DB")), api_key="secret")

    meta, body = _call(application, "/health")
    assert meta["status"] == "200 OK"
    assert json.loads(body) == {"status": "ok"}

    meta, body = _call(application)
    assert meta["status"] == "200 OK"
    assert meta["headers"]["Content-Type"].startswith("text/html")
    assert b"Capture operations" in body
    assert b"Executive" in body
    assert b"Kalshi" in body
    assert b"setInterval(load,10000)" in body
    assert b"API contract watch" in body
    assert b'data-tz="America/Sao_Paulo"' in body
    assert b'data-hours="168"' in body

    meta, body = _call(application, "/data-capabilities")
    assert meta["status"] == "200 OK"
    assert meta["headers"]["Content-Type"].startswith("text/html")
    assert b"Quais perguntas os dados respondem?" in body
    assert b"78 / 82" not in body
    assert b"Verifique a sua instala" in body
    assert b"Posso criar cen\xc3\xa1rios de combos?" in body


def test_api_key_protects_api_routes(monkeypatch):
    monkeypatch.setattr(api_app.service, "summary", lambda conn, source: {
        "source": source, "detections_by_classification": [], "evidence_packages_total": 0,
        "raw_snapshots": [], "last_runs": [], "database_size_bytes": 0, "generated_at": "t0",
    })
    application = api_app.make_app(connect=FakeConnection, api_key="secret")

    meta, body = _call(application, "/api/summary")
    assert meta["status"] == "401 Unauthorized"
    assert json.loads(body)["error"] == "missing or invalid X-API-Key"

    meta, _ = _call(application, "/api/summary", query="_header_api_key=secret")
    assert meta["status"] == "401 Unauthorized"

    meta, body = _call(application, "/api/summary", api_key="secret")
    assert meta["status"] == "200 OK"
    assert json.loads(body)["database_size_bytes"] == 0


def test_empty_api_key_environment_does_not_enable_auth(monkeypatch):
    monkeypatch.setenv("API_KEY", "")
    monkeypatch.setattr(api_app.service, "summary", lambda conn, source: {
        "source": source, "detections_by_classification": [], "evidence_packages_total": 0,
        "raw_snapshots": [], "last_runs": [], "database_size_bytes": 0, "generated_at": "t0",
    })
    application = api_app.make_app(connect=FakeConnection)

    meta, body = _call(application, "/api/summary")
    assert meta["status"] == "200 OK"
    assert json.loads(body)["database_size_bytes"] == 0


def test_observability_route_selects_its_logical_database(monkeypatch):
    seen = []
    observed_hours = []

    def observability(conn, source, hours=None):
        observed_hours.append(hours)
        return {"source": source, "hours": hours or 168, "endpoints": [], "history": [], "endpoint_history": []}

    monkeypatch.setattr(api_app.service, "endpoint_observability", observability)

    def connect(source):
        seen.append(source)
        return FakeConnection()

    application = api_app.make_app(connect=connect)
    meta, body = _call(application, "/api/observability/polymarket/endpoints", "hours=6")
    assert meta["status"] == "200 OK"
    assert json.loads(body)["source"] == "polymarket"
    assert seen == ["polymarket"]
    assert observed_hours == [6]

    meta, _ = _call(application, "/api/observability/not-a-source/endpoints")
    assert meta["status"] == "400 Bad Request"


def test_contract_observability_route_selects_its_logical_database(monkeypatch):
    seen = []
    monkeypatch.setattr(api_app.service, "contract_observability", lambda conn, source: {
        "source": source, "capturable_operations": 2, "inventory_only_operations": 1, "recent_changes": [],
    })

    def connect(source):
        seen.append(source)
        return FakeConnection()

    application = api_app.make_app(connect=connect)
    meta, body = _call(application, "/api/observability/polymarket/contracts")
    assert meta["status"] == "200 OK"
    assert json.loads(body)["capturable_operations"] == 2
    assert seen == ["polymarket"]


def test_detection_and_evidence_routes_forward_filters(monkeypatch):
    calls = []

    def detections(conn, **kwargs):
        calls.append(("detections", kwargs))
        return {"items": []}

    def evidence(conn, **kwargs):
        calls.append(("evidence", kwargs))
        return {"items": []}

    monkeypatch.setattr(api_app.service, "list_detections", detections)
    monkeypatch.setattr(api_app.service, "list_evidence", evidence)
    application = api_app.make_app(connect=FakeConnection)

    meta, _ = _call(application, "/api/detections", "source=kalshi&jurisdiction=BR&classification=prohibited&limit=20&offset=5")
    assert meta["status"] == "200 OK"
    assert calls[0] == ("detections", {"jurisdiction": "BR", "classification": "prohibited", "limit": 20, "offset": 5})

    meta, _ = _call(application, "/api/evidence", "source=kalshi&offset=-1")
    assert meta["status"] == "200 OK"
    assert calls[1] == ("evidence", {"jurisdiction": None, "classification": None, "limit": 50, "offset": 0})


def test_cross_source_pagination_orders_before_applying_offset(monkeypatch):
    class SourceConnection(FakeConnection):
        def __init__(self, source):
            self.source = source

    data = {
        "kalshi": [{"source": "kalshi_market", "market_id": "k3", "jurisdiction": "BR", "detected_at": "2026-01-03"},
                   {"source": "kalshi_market", "market_id": "k1", "jurisdiction": "BR", "detected_at": "2026-01-01"}],
        "polymarket": [{"source": "polymarket_market", "market_id": "p4", "jurisdiction": "BR", "detected_at": "2026-01-04"},
                       {"source": "polymarket_market", "market_id": "p2", "jurisdiction": "BR", "detected_at": "2026-01-02"}],
    }
    def listing(conn, *, limit, offset, **kwargs):
        return {"items": data[conn.source][offset:offset + limit]}
    monkeypatch.setattr(api_app.service, "list_detections", listing)
    application = api_app.make_app(connect=SourceConnection)
    meta, body = _call(application, "/api/detections", "limit=2&offset=1")
    result = json.loads(body)
    assert meta["status"] == "200 OK"
    assert [item["market_id"] for item in result["items"]] == ["k3", "p2"]
    assert result["offset"] == 1


def test_detail_errors_methods_and_head(monkeypatch):
    monkeypatch.setattr(api_app.service, "get_detection", lambda conn, source, market: None)
    application = api_app.make_app(connect=FakeConnection)

    meta, body = _call(application, "/api/detections/kalshi_market/NOPE")
    assert meta["status"] == "404 Not Found"
    assert json.loads(body)["error"] == "no detection for that market"

    meta, body = _call(application, "/api/evidence/not-an-id")
    assert meta["status"] == "400 Bad Request"
    assert body

    meta, _ = _call(application, "/api/summary", method="POST")
    assert meta["status"] == "405 Method Not Allowed"

    meta, body = _call(application, "/health", method="HEAD")
    assert meta["status"] == "200 OK"
    assert body == b""


def test_unexpected_exception_is_not_leaked_to_client(monkeypatch):
    monkeypatch.setattr(api_app.service, "summary", lambda conn: (_ for _ in ()).throw(RuntimeError("DATABASE_URL=secret")))
    application = api_app.make_app(connect=FakeConnection)

    meta, body = _call(application, "/api/summary")
    assert meta["status"] == "500 Internal Server Error"
    assert json.loads(body) == {"error": "internal server error"}
