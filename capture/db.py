"""Postgres access. Deliberately boring: a connection factory plus one insert
function per raw table. No ORM — at this stage it would add a layer of
indirection for no benefit, and psycopg3 already gives clean parameterised
SQL with proper JSONB adaptation.
"""
from __future__ import annotations

import json
import hashlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from typing import Any, Iterator

import psycopg

from .config import settings
from .http_observation import HttpObservation
from .contracts import (
    EndpointContract,
    classify_change,
    endpoint_data_classification,
    endpoint_execution_strategy,
    sha256,
)


DATABASE_URLS = {
    "kalshi": settings.kalshi_database_url,
    "polymarket": settings.polymarket_database_url,
}


@dataclass(frozen=True)
class CaptureTask:
    """A leased unit of resumable endpoint work."""

    task_id: int
    endpoint_key: str
    resource_key: str
    request_parameters: dict[str, Any]
    checkpoint: dict[str, Any]


@contextmanager
def get_connection(source: str = "kalshi") -> Iterator[psycopg.Connection]:
    """Open one of the two logical source databases in the predictions instance."""
    try:
        url = DATABASE_URLS[source]
    except KeyError as exc:
        raise ValueError(f"unknown database source {source!r}") from exc
    conn = psycopg.connect(url, autocommit=True)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def detection_run_lock(conn: psycopg.Connection) -> Iterator[None]:
    """Serialize full detection passes in this database, including manual runs.

    The session-level advisory lock survives the autocommitted inserts in a pass;
    PostgreSQL also releases it automatically if the connection is lost.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(%s)", (0x5043444554454354,))
    try:
        yield
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(%s)", (0x5043444554454354,))


def _payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _schema_fingerprint(value: Any) -> str | None:
    """Hash only the JSON structure, not values, to detect contract drift."""
    if value is None:
        return None

    def shape(item: Any) -> Any:
        if isinstance(item, dict):
            return {key: shape(item[key]) for key in sorted(item)}
        if isinstance(item, list):
            # Samples retain heterogeneous list members without making response
            # size influence the structural contract fingerprint.
            return [shape(entry) for entry in item[:8]]
        return type(item).__name__

    canonical = json.dumps(shape(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def insert_endpoint_response(
    conn: psycopg.Connection,
    *,
    endpoint_key: str,
    request_url: str,
    request_parameters: dict[str, Any] | None,
    http_status: int,
    payload_bytes: bytes,
    response_content_type: str | None = "application/json",
    response_headers: dict[str, str] | None = None,
    payload_json: Any | None = None,
    run_id: int | None = None,
    contract_version: str = "unclassified",
    quarantined_reason: str | None = None,
    storage_schema: str = "raw",
) -> None:
    """Persist one upstream response in the source-local universal raw envelope.

    The byte body is mandatory. JSON parsing is optional so a content-type or
    shape change cannot cause data loss before an adapter is updated.
    """
    if storage_schema not in {"raw", "restricted_raw"}:
        raise ValueError(f"unsupported endpoint response storage schema: {storage_schema!r}")
    parameters = request_parameters or {}
    request_material = json.dumps(
        {"url": request_url, "parameters": parameters}, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO {storage_schema}.endpoint_responses (
                _run_id, endpoint_key, request_url, request_parameters, request_sha256,
                http_status, response_content_type, response_headers, payload_bytes,
                payload_json, payload_sha256, payload_schema_fingerprint,
                contract_version, is_quarantined, quarantine_reason
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id, endpoint_key, request_url, json.dumps(parameters), hashlib.sha256(request_material).hexdigest(),
                http_status, response_content_type.split(";", 1)[0] if response_content_type else None,
                json.dumps(response_headers or {}), payload_bytes,
                json.dumps(payload_json) if payload_json is not None else None,
                hashlib.sha256(payload_bytes).hexdigest(), _schema_fingerprint(payload_json),
                contract_version, quarantined_reason is not None, quarantined_reason,
            ),
        )


def response_observer(
    conn: psycopg.Connection, run_id: int, *, storage_schema: str = "raw",
    endpoint_key_override: str | None = None,
):
    """Persist upstream responses under their stable registry operation key."""
    def persist(observation: HttpObservation) -> None:
        insert_endpoint_response(
            conn,
            endpoint_key=endpoint_key_override or observation.endpoint_key,
            request_url=observation.request_url,
            request_parameters=observation.request_parameters,
            http_status=observation.http_status,
            payload_bytes=observation.body,
            response_content_type=observation.content_type,
            response_headers=observation.headers,
            payload_json=observation.json_body,
            run_id=run_id,
            storage_schema=storage_schema,
        )
        heartbeat_endpoint_run(conn, run_id)
    return persist


def record_endpoint_contract(conn: psycopg.Connection, contract: EndpointContract) -> str:
    """Upsert an endpoint registry entry and record an immutable contract diff."""
    document_hash = sha256(contract.document)
    with conn.cursor() as cur:
        data_classification, execution_scope = endpoint_data_classification(contract)
        strategy = endpoint_execution_strategy(contract)
        capturable = contract.method == "GET" and contract.mutability == "read_only"
        visibility = "public" if contract.authentication == "none" else "authenticated" if contract.authentication == "required" else "unknown"
        cur.execute(
            """
            SELECT _id, contract_json, contract_sha256
            FROM operations.contract_snapshots
            WHERE endpoint_key = %s
            ORDER BY observed_at DESC, _id DESC LIMIT 1
            """, (contract.endpoint_key,)
        )
        previous = cur.fetchone()
        previous_document = previous[1] if previous else None
        kind, severity, summary = classify_change(previous_document, contract.document)
        cur.execute(
            """
            INSERT INTO operations.endpoint_registry (
                endpoint, host, method, capture_decision, decision_reason, path_template,
                visibility, mutability, authentication, parameter_contract, response_media_types,
                documentation_url, documentation_sha256, documentation_confidence, data_classification,
                execution_scope, last_seen_at, last_change_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'authoritative', %s, %s, now(), now())
            ON CONFLICT (endpoint) DO UPDATE SET
                host = EXCLUDED.host, method = EXCLUDED.method, path_template = EXCLUDED.path_template,
                capture_decision = EXCLUDED.capture_decision, decision_reason = EXCLUDED.decision_reason,
                mutability = EXCLUDED.mutability, authentication = EXCLUDED.authentication,
                parameter_contract = EXCLUDED.parameter_contract, response_media_types = EXCLUDED.response_media_types,
                documentation_url = EXCLUDED.documentation_url, documentation_sha256 = EXCLUDED.documentation_sha256,
                documentation_confidence = EXCLUDED.documentation_confidence,
                data_classification = EXCLUDED.data_classification, execution_scope = EXCLUDED.execution_scope,
                last_seen_at = now(), last_change_at = now()
            """,
            (
                contract.endpoint_key, contract.host, contract.method,
                "captured" if capturable else "out_of_scope",
                "Documented GET eligible for restricted collection." if capturable and execution_scope == "restricted" else
                "Documented public GET eligible for capture." if capturable else
                "Inventory only: operation is not a documented read-only GET.",
                contract.path_template, visibility, contract.mutability, contract.authentication,
                json.dumps(contract.parameter_contract), json.dumps(contract.response_media_types),
                contract.documentation_url, document_hash, data_classification, execution_scope,
            ),
        )
        cur.execute(
            """
            INSERT INTO operations.endpoint_execution_strategies (
                endpoint_key, strategy_kind, readiness, storage_schema,
                required_inputs, parent_endpoint_keys, rationale
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (endpoint_key) DO UPDATE SET
                strategy_kind = EXCLUDED.strategy_kind,
                readiness = EXCLUDED.readiness,
                storage_schema = EXCLUDED.storage_schema,
                required_inputs = EXCLUDED.required_inputs,
                parent_endpoint_keys = EXCLUDED.parent_endpoint_keys,
                rationale = EXCLUDED.rationale,
                updated_at = now()
            """,
            (
                contract.endpoint_key, strategy.strategy_kind, strategy.readiness,
                strategy.storage_schema, json.dumps(strategy.required_inputs),
                json.dumps(strategy.parent_endpoint_keys), strategy.rationale,
            ),
        )
        if previous and previous[2] == document_hash:
            return "compatible"
        cur.execute(
            """
            INSERT INTO operations.contract_snapshots (
                endpoint_key, source_url, source_kind, contract_json, contract_sha256, contract_fingerprint
            ) VALUES (%s, %s, %s, %s, %s, %s) RETURNING _id
            """, (contract.endpoint_key, contract.documentation_url, contract.source_kind, json.dumps(contract.document), document_hash, document_hash)
        )
        snapshot_id = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO operations.contract_changes (
                endpoint_key, previous_snapshot_id, current_snapshot_id, change_kind, severity, change_summary, change_json
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (contract.endpoint_key, previous[0] if previous else None, snapshot_id, kind, severity, summary, json.dumps({"current_sha256": document_hash}))
        )
    return kind


def refresh_endpoint_execution_strategies(conn: psycopg.Connection) -> int:
    """Recompute local readiness from already-versioned endpoint contracts.

    A collector-policy deployment must not wait for an upstream documentation
    fetch before the durable execution ledger reflects its new adapter. The
    authoritative contract snapshot stays unchanged; only this local strategy
    projection is refreshed.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT endpoint, host, method, path_template, authentication, mutability,
                   parameter_contract, response_media_types, documentation_url
            FROM operations.endpoint_registry
            """
        )
        rows = cur.fetchall()
        refreshed = 0
        for (
            endpoint_key, host, method, path_template, authentication, mutability,
            parameter_contract, response_media_types, documentation_url,
        ) in rows:
            contract = EndpointContract(
                endpoint_key=endpoint_key, host=host, method=method,
                path_template=path_template or endpoint_key.split(":", 2)[-1],
                authentication=authentication, mutability=mutability,
                parameter_contract=parameter_contract or {},
                response_media_types=response_media_types or [],
                documentation_url=documentation_url or "local://endpoint-registry",
                document={}, source_kind="registry",
            )
            strategy = endpoint_execution_strategy(contract)
            cur.execute(
                """
                INSERT INTO operations.endpoint_execution_strategies (
                    endpoint_key, strategy_kind, readiness, storage_schema,
                    required_inputs, parent_endpoint_keys, rationale
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (endpoint_key) DO UPDATE SET
                    strategy_kind = EXCLUDED.strategy_kind,
                    readiness = EXCLUDED.readiness,
                    storage_schema = EXCLUDED.storage_schema,
                    required_inputs = EXCLUDED.required_inputs,
                    parent_endpoint_keys = EXCLUDED.parent_endpoint_keys,
                    rationale = EXCLUDED.rationale,
                    updated_at = now()
                """,
                (
                    endpoint_key, strategy.strategy_kind, strategy.readiness,
                    strategy.storage_schema, json.dumps(strategy.required_inputs),
                    json.dumps(strategy.parent_endpoint_keys), strategy.rationale,
                ),
            )
            refreshed += 1
    return refreshed


def insert_kalshi_market(conn: psycopg.Connection, market: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.markets (ticker, event_ticker, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (market["ticker"], market.get("event_ticker"), run_id, _payload_hash(market), json.dumps(market), observed_at),
        )


def insert_kalshi_event(conn: psycopg.Connection, event: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.events (event_ticker, is_multivariate, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (event["event_ticker"], bool(event.get("_mve", False)), run_id, _payload_hash(event), json.dumps(event), observed_at),
        )


def insert_kalshi_series(conn: psycopg.Connection, series: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.series (ticker, category, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (series["ticker"], series.get("category"), run_id, _payload_hash(series), json.dumps(series), observed_at),
        )


def insert_polymarket_market(conn: psycopg.Connection, market: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    # Gamma API markets use "conditionId"; fall back to "id" defensively in
    # case a caller passes a market shape that lacks it.
    condition_id = market.get("conditionId") or market.get("id") or ""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.markets (condition_id, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (condition_id, run_id, _payload_hash(market), json.dumps(market), observed_at),
        )


def insert_polymarket_event(conn: psycopg.Connection, event: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    event_id = event.get("id") or ""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.events (event_id, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (event_id, run_id, _payload_hash(event), json.dumps(event), observed_at),
        )


def insert_polymarket_series(conn: psycopg.Connection, series: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    series_id = str(series.get("id") or series.get("series_id") or "")
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.series (series_id, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (series_id, run_id, _payload_hash(series), json.dumps(series), observed_at),
        )


def insert_kalshi_orderbook(
    conn: psycopg.Connection, ticker: str, orderbook: dict[str, Any], run_id: int | None = None
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.order_books (ticker, _run_id, _payload_sha256, _payload)
            VALUES (%s, %s, %s, %s)
            """,
            (ticker, run_id, _payload_hash(orderbook), json.dumps(orderbook)),
        )


def insert_kalshi_trade(conn: psycopg.Connection, trade: dict[str, Any], run_id: int | None = None, *, observed_at=None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.trades (trade_id, ticker, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (trade["trade_id"], trade["ticker"], run_id, _payload_hash(trade), json.dumps(trade), observed_at),
        )


def insert_kalshi_candlesticks(
    conn: psycopg.Connection,
    ticker: str,
    response: dict[str, Any],
    *,
    series_ticker: str | None = None,
    period_interval: int | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
    run_id: int | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.candlesticks
                (ticker, series_ticker, period_interval, start_ts, end_ts, _run_id, _payload_sha256, _payload)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                ticker,
                series_ticker,
                period_interval,
                start_ts,
                end_ts,
                run_id,
                _payload_hash(response),
                json.dumps(response),
            ),
        )


def insert_polymarket_clob_book(
    conn: psycopg.Connection, token_id: str, book: dict[str, Any], run_id: int | None = None, *, observed_at=None
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.clob_books (token_id, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (token_id, run_id, _payload_hash(book), json.dumps(book), observed_at),
        )


def insert_polymarket_price_history(
    conn: psycopg.Connection,
    token_id: str,
    response: dict[str, Any],
    *,
    fidelity: int | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
    run_id: int | None = None,
    observed_at=None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw.price_history
                (token_id, fidelity, start_ts, end_ts, _run_id, _payload_sha256, _payload, _observed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()))
            """,
            (token_id, fidelity, start_ts, end_ts, run_id, _payload_hash(response), json.dumps(response), observed_at),
        )


# Detection reads the latest snapshot of each record from these raw tables.
# (table, id_column) keyed by the detection source name — internal constants,
# not user input, so the f-string interpolation in iter_latest_raw is safe.
DETECTION_SOURCES: dict[str, tuple[str, str]] = {
    "kalshi_market": ("raw.markets", "ticker"),
    "kalshi_event": ("raw.events", "event_ticker"),
    "kalshi_series": ("raw.series", "ticker"),
    "polymarket_market": ("raw.markets", "condition_id"),
    "polymarket_event": ("raw.events", "event_id"),
}


def iter_latest_raw(
    conn: psycopg.Connection, source: str
) -> Iterator[tuple[int, str, dict[str, Any]]]:
    """Yield (raw_row_id, market_id, raw_json) for the LATEST snapshot of each
    record in one raw table — detection classifies the current state of each
    market, not every historical snapshot of it.
    """
    if source not in DETECTION_SOURCES:
        raise ValueError(f"unknown detection source {source!r}")
    table, id_col = DETECTION_SOURCES[source]
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT DISTINCT ON ({id_col}) _id, {id_col}, _payload
            FROM {table}
            ORDER BY {id_col}, _observed_at DESC, _id DESC
            """
        )
        for row in cur:
            yield row[0], row[1], row[2]


def insert_market_detection(
    conn: psycopg.Connection,
    *,
    source: str,
    market_id: str,
    jurisdiction: str,
    classification: str,
    matched_entities: list[dict[str, Any]],
    raw_ref: int | None = None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO compliance.detections
                (source, market_id, jurisdiction, classification, matched_entities, raw_ref)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                source,
                market_id,
                jurisdiction,
                classification,
                json.dumps(matched_entities),
                raw_ref,
            ),
        )


# --- Evidence-package assembly reads (roadmap step 4) -----------------------

def iter_detected_markets(
    conn: psycopg.Connection,
    jurisdiction: str | None = None,
    classification: str | None = None,
) -> Iterator[tuple[str, str, str]]:
    """Yield the distinct (source, market_id, jurisdiction) tuples that have at
    least one detection, optionally filtered — the set of markets worth building
    an evidence package for.
    """
    clauses = ["classification <> 'no-match'"]
    params: list[Any] = []
    if jurisdiction is not None:
        clauses.append("jurisdiction = %s")
        params.append(jurisdiction)
    if classification is not None:
        clauses.append("classification = %s")
        params.append(classification)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT source, market_id, jurisdiction FROM (
                SELECT DISTINCT ON (source, market_id, jurisdiction)
                    source, market_id, jurisdiction, classification
                FROM compliance.detections
                ORDER BY source, market_id, jurisdiction, detected_at DESC, _id DESC
            ) latest
            {where}
            ORDER BY source, market_id
            """,
            tuple(params),
        )
        for row in cur:
            yield row[0], row[1], row[2]


def get_detection_summary(
    conn: psycopg.Connection, source: str, market_id: str, jurisdiction: str
) -> dict[str, Any] | None:
    """The detection picture for one market+jurisdiction: when it was FIRST seen,
    plus the LATEST verdict (classification + matched entities). Returns None if
    the market was never flagged for this jurisdiction.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                MIN(detected_at) FILTER (WHERE classification <> 'no-match') AS first_detected_at,
                MAX(detected_at)  AS latest_detected_at,
                (ARRAY_AGG(classification   ORDER BY detected_at DESC, _id DESC))[1] AS classification,
                (ARRAY_AGG(matched_entities  ORDER BY detected_at DESC, _id DESC))[1] AS matched_entities,
                (ARRAY_AGG(raw_ref           ORDER BY detected_at DESC, _id DESC))[1] AS raw_ref
            FROM compliance.detections
            WHERE source = %s AND market_id = %s AND jurisdiction = %s
            """,
            (source, market_id, jurisdiction),
        )
        row = cur.fetchone()
    if row is None or row[0] is None:
        return None
    return {
        "first_detected_at": row[0],
        "latest_detected_at": row[1],
        "classification": row[2],
        "matched_entities": row[3],
        "raw_ref": row[4],
    }


def get_raw_snapshot_bounds(
    conn: psycopg.Connection, source: str, market_id: str
) -> dict[str, Any] | None:
    """The first and latest stored raw snapshot of one market. The frozen
    evidence is the raw JSON; keeping both bounds shows whether the market was
    edited upstream between first detection and now.
    """
    if source not in DETECTION_SOURCES:
        raise ValueError(f"unknown detection source {source!r}")
    table, id_col = DETECTION_SOURCES[source]
    out: dict[str, Any] = {}
    with conn.cursor() as cur:
        for label, order in (("first", "ASC"), ("latest", "DESC")):
            cur.execute(
                f"""
                SELECT _id, _observed_at, _payload
                FROM {table}
                WHERE {id_col} = %s
                ORDER BY _observed_at {order}, _id {order}
                LIMIT 1
                """,
                (market_id,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            out[label] = {"raw_ref": row[0], "fetched_at": row[1], "raw_json": row[2]}
    return out


def get_raw_snapshot_by_ref(conn: psycopg.Connection, source: str, market_id: str, raw_ref: int) -> dict[str, Any] | None:
    """Find the exact immutable snapshot used for a detection."""
    if source not in DETECTION_SOURCES:
        raise ValueError(f"unknown detection source {source!r}")
    table, id_col = DETECTION_SOURCES[source]
    with conn.cursor() as cur:
        cur.execute(f"SELECT _id, _observed_at, _payload FROM {table} WHERE _id = %s AND {id_col} = %s", (raw_ref, market_id))
        row = cur.fetchone()
    return {"raw_ref": row[0], "fetched_at": row[1], "raw_json": row[2]} if row else None


def get_latest_timeline(
    conn: psycopg.Connection, table: str, key_col: str, key_val: str
) -> dict[str, Any] | None:
    """Latest stored timeline row (candlesticks / price-history) for one key.
    `table`/`key_col` are internal constants from the evidence builder, not user
    input, so the interpolation is safe.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT _observed_at, _payload
            FROM {table}
            WHERE {key_col} = %s
            ORDER BY _observed_at DESC, _id DESC
            LIMIT 1
            """,
            (key_val,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {"fetched_at": row[0], "raw_json": row[1]}


def insert_evidence_package(
    conn: psycopg.Connection,
    *,
    source: str,
    market_id: str,
    jurisdiction: str,
    classification: str,
    package_sha256: str,
    package_json: dict[str, Any],
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO compliance.evidence_packages
                (source, market_id, jurisdiction, classification, package_sha256, package_json)
            VALUES (%s, %s, %s, %s, %s, %s) RETURNING _id
            """,
            (
                source,
                market_id,
                jurisdiction,
                classification,
                package_sha256,
                json.dumps(package_json),
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return row[0]


def log_capture_start(conn: psycopg.Connection, trigger: str = "manual") -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO operations.capture_runs (trigger) VALUES (%s) RETURNING _id",
            (trigger,),
        )
        row = cur.fetchone()
        assert row is not None
        return row[0]


def log_capture_finish(conn: psycopg.Connection, capture_run_id: int, error: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_runs
            SET finished_at = %s, status = %s, error = %s
            WHERE _id = %s
            """,
            (datetime.now(timezone.utc), "failed" if error else "succeeded", error, capture_run_id),
        )


def recover_stale_runs(conn: psycopg.Connection, *, timeout: timedelta = timedelta(minutes=15)) -> None:
    """Close executions abandoned by a terminated worker before a new sweep.

    A process can be stopped between ``log_run_start`` and its exception
    handler (for example by Docker or a host restart).  Those rows must not
    remain ``running`` indefinitely: the dashboard would report a false
    active capture and a future scheduler could refuse to lease the endpoint.
    Only rows whose heartbeat is older than ``timeout`` are changed, so a
    genuinely active worker remains untouched.
    """
    cutoff = datetime.now(timezone.utc) - timeout
    message = "Marked stale automatically: worker heartbeat exceeded recovery timeout."
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.endpoint_runs
            SET status = 'stale', finished_at = %s, error = %s
            WHERE status = 'running' AND finished_at IS NULL AND heartbeated_at < %s
            """,
            (datetime.now(timezone.utc), message, cutoff),
        )
        cur.execute(
            """
            UPDATE operations.capture_runs capture
            SET status = 'stale', finished_at = %s, error = %s
            WHERE capture.status = 'running' AND capture.finished_at IS NULL
              AND capture.started_at < %s
              AND NOT EXISTS (
                  SELECT 1 FROM operations.endpoint_runs endpoint
                  WHERE endpoint.capture_run_id = capture._id
                    AND endpoint.status = 'running' AND endpoint.finished_at IS NULL
              )
            """,
            (datetime.now(timezone.utc), message, cutoff),
        )


def heartbeat_endpoint_run(conn: psycopg.Connection, run_id: int) -> None:
    """Record progress after each preserved upstream response."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE operations.endpoint_runs SET heartbeated_at = %s WHERE _id = %s AND status = 'running'",
            (datetime.now(timezone.utc), run_id),
        )


def _task_request_hash(endpoint_key: str, resource_key: str, request_parameters: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(
            {"endpoint_key": endpoint_key, "resource_key": resource_key, "request_parameters": request_parameters},
            sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")
    ).hexdigest()


def enqueue_capture_task(
    conn: psycopg.Connection,
    *,
    endpoint_key: str,
    resource_key: str = "",
    request_parameters: dict[str, Any] | None = None,
    priority: int = 100,
    next_attempt_at: datetime | None = None,
) -> None:
    """Insert one idempotent task without replacing an active lease."""
    parameters = request_parameters or {}
    request_hash = _task_request_hash(endpoint_key, resource_key, parameters)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO operations.capture_tasks (
                endpoint_key, resource_key, request_parameters, request_sha256, priority, next_attempt_at
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (endpoint_key, resource_key, request_sha256) DO UPDATE SET
                priority = LEAST(operations.capture_tasks.priority, EXCLUDED.priority),
                next_attempt_at = CASE
                    WHEN operations.capture_tasks.status = 'pending'
                    THEN LEAST(operations.capture_tasks.next_attempt_at, EXCLUDED.next_attempt_at)
                    ELSE operations.capture_tasks.next_attempt_at
                END
            WHERE operations.capture_tasks.status <> 'leased'
            """,
            (endpoint_key, resource_key, json.dumps(parameters), request_hash, priority, next_attempt_at or datetime.now(timezone.utc)),
        )


def unprocessed_fanout_responses(
    conn: psycopg.Connection, *, parent_endpoint_key: str, limit: int = 10,
    checkpoint_key: str | None = None, latest_first: bool = False,
) -> list[tuple[int, Any]]:
    """Return parent responses not expanded under this versioned fan-out policy.

    A coverage-oriented collector can request the newest parent first. Advancing
    the watermark then intentionally skips an obsolete backlog of identifiers
    while retaining every original parent response in the append-only layer.
    """
    checkpoint = checkpoint_key or parent_endpoint_key
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT response._id, response.payload_json
            FROM raw.endpoint_responses response
            WHERE response.endpoint_key = %s AND response.http_status BETWEEN 200 AND 299
              AND response.payload_json IS NOT NULL
              AND response._id > COALESCE((
                    SELECT last_response_id FROM operations.fanout_checkpoints
                    WHERE parent_endpoint_key = %s
              ), 0)
            ORDER BY response._id {order}
            LIMIT %s
            """.format(order="DESC" if latest_first else "ASC"),
            (parent_endpoint_key, checkpoint, limit),
        )
        return [(row[0], row[1]) for row in cur.fetchall()]


def advance_fanout_checkpoint(
    conn: psycopg.Connection, *, parent_endpoint_key: str, response_id: int,
    checkpoint_key: str | None = None,
) -> None:
    """Advance a versioned watermark only after all child tasks exist."""
    checkpoint = checkpoint_key or parent_endpoint_key
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO operations.fanout_checkpoints (parent_endpoint_key, last_response_id)
            VALUES (%s, %s)
            ON CONFLICT (parent_endpoint_key) DO UPDATE
            SET last_response_id = GREATEST(operations.fanout_checkpoints.last_response_id, EXCLUDED.last_response_id),
                updated_at = now()
            """,
            (checkpoint, response_id),
        )


def reclaim_expired_task_leases(conn: psycopg.Connection) -> None:
    """Make abandoned task leases available again after their explicit expiry."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_tasks
            SET status = 'pending', lease_owner = NULL, lease_expires_at = NULL,
                last_error = COALESCE(last_error, 'Lease expired before completion.')
            WHERE status = 'leased' AND lease_expires_at < %s
            """,
            (datetime.now(timezone.utc),),
        )


def prioritize_unobserved_endpoint_tasks(
    conn: psycopg.Connection, *, endpoint_prefix: str, priority: int = 5,
) -> None:
    """Give one source-derived task per uncovered public endpoint first turn.

    A deep catalogue can produce tens of thousands of valid child tasks. This
    does not discard that backlog: it only brings one pending task for each
    endpoint with no successful raw response ahead of bulk breadth. Failed
    probes intentionally retain their exponential backoff; otherwise a
    documented-but-currently-rejected route would be immediately reclaimed on
    every scheduler pass. The normal cadence resumes the complete append-only
    walk once every route has an auditable first snapshot.
    """
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH uncovered AS (
                SELECT registry.endpoint
                FROM operations.endpoint_registry registry
                JOIN operations.endpoint_execution_strategies strategy
                  ON strategy.endpoint_key = registry.endpoint
                WHERE registry.endpoint LIKE %s || '%%'
                  AND registry.capture_decision = 'captured'
                  AND registry.execution_scope = 'public'
                  AND strategy.readiness = 'ready'
                  AND NOT EXISTS (
                      SELECT 1 FROM raw.endpoint_responses response
                      WHERE response.endpoint_key = registry.endpoint
                        AND response.http_status BETWEEN 200 AND 299
                  )
            ), candidate AS (
                SELECT DISTINCT ON (task.endpoint_key) task._id
                FROM operations.capture_tasks task
                JOIN uncovered ON uncovered.endpoint = task.endpoint_key
                WHERE task.status IN ('pending', 'succeeded')
                ORDER BY task.endpoint_key,
                    CASE task.status WHEN 'pending' THEN 0 ELSE 1 END,
                    task.next_attempt_at DESC, task._id DESC
            )
            UPDATE operations.capture_tasks task
            SET priority = LEAST(task.priority, %s),
                next_attempt_at = LEAST(task.next_attempt_at, %s)
            FROM candidate
            WHERE task._id = candidate._id
            """,
            (endpoint_prefix, priority, now),
        )


def claim_capture_task(
    conn: psycopg.Connection, *, worker_id: str, lease_for: timedelta = timedelta(minutes=10),
    execution_scope: str | None = None, endpoint_prefix: str | None = None,
) -> CaptureTask | None:
    """Atomically lease the next ready task in an optional scope and prefix.

    Prefix isolation prevents a source-specific restricted worker from leasing
    a task belonging to another provider host merely because both store data in
    the same logical source database.
    """
    if execution_scope not in {None, "public", "restricted"}:
        raise ValueError(f"unsupported capture execution scope: {execution_scope!r}")
    reclaim_expired_task_leases(conn)
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH candidate AS (
                SELECT _id FROM operations.capture_tasks
                WHERE status IN ('pending', 'failed', 'succeeded') AND next_attempt_at <= %s
                  AND (%s::text IS NULL OR endpoint_key LIKE %s::text || '%%')
                  AND (%s::text IS NULL OR EXISTS (
                      SELECT 1 FROM operations.endpoint_registry registry
                      WHERE registry.endpoint = operations.capture_tasks.endpoint_key
                        AND registry.execution_scope = %s::text
                  ))
                ORDER BY priority, next_attempt_at, _id
                FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE operations.capture_tasks task
            SET status = 'leased', lease_owner = %s, lease_expires_at = %s,
                last_attempt_at = %s, attempt_count = task.attempt_count + 1
            FROM candidate
            WHERE task._id = candidate._id
            RETURNING task._id, task.endpoint_key, task.resource_key, task.request_parameters, task.checkpoint
            """,
            (now, endpoint_prefix, endpoint_prefix, execution_scope, execution_scope, worker_id, now + lease_for, now),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return CaptureTask(task_id=row[0], endpoint_key=row[1], resource_key=row[2], request_parameters=row[3], checkpoint=row[4])


def finish_capture_task(
    conn: psycopg.Connection,
    *,
    task_id: int,
    worker_id: str,
    success: bool,
    next_attempt_at: datetime,
    error: str | None = None,
    checkpoint: dict[str, Any] | None = None,
    terminal: bool = True,
) -> None:
    """Finish a task only if the calling worker still owns its lease."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_tasks
            SET status = %s, next_attempt_at = %s, last_success_at = CASE WHEN %s THEN %s ELSE last_success_at END,
                checkpoint = %s, lease_owner = NULL, lease_expires_at = NULL, last_error = %s
            WHERE _id = %s AND status = 'leased' AND lease_owner = %s
            """,
            (
                ("succeeded" if terminal else "pending") if success else "failed",
                next_attempt_at, success, datetime.now(timezone.utc), json.dumps(checkpoint or {}),
                None if success else error, task_id, worker_id,
            ),
        )


def disable_other_endpoint_tasks(
    conn: psycopg.Connection, *, endpoint_key: str, keep_task_id: int, reason: str,
) -> None:
    """Open a per-endpoint circuit breaker while retaining one probe task.

    Some providers document a GET which can currently reject every valid
    source-derived input. Keeping one failed task preserves a periodic probe;
    disabling the sibling backlog prevents an upstream contract contradiction
    from starving unrelated public capture.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_tasks
            SET status = 'disabled', lease_owner = NULL, lease_expires_at = NULL,
                last_error = COALESCE(last_error, %s)
            WHERE endpoint_key = %s
              AND _id <> %s
              AND status <> 'leased'
            """,
            (reason, endpoint_key, keep_task_id),
        )


def log_run_start(
    conn: psycopg.Connection, source: str, resource: str, capture_run_id: int | None = None
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO operations.endpoint_runs (capture_run_id, endpoint, started_at)
            VALUES (%s, %s, %s) RETURNING _id
            """,
            (capture_run_id, resource, datetime.now(timezone.utc)),
        )
        row = cur.fetchone()
        assert row is not None
        return row[0]


def log_run_finish(
    conn: psycopg.Connection, run_id: int, rows_written: int, error: str | None = None
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.endpoint_runs
            SET finished_at = %s, heartbeated_at = %s, rows_written = %s,
                error = %s, status = %s
            WHERE _id = %s
            """,
            (datetime.now(timezone.utc), datetime.now(timezone.utc), rows_written, error,
             "failed" if error else "succeeded", run_id),
        )
