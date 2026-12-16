"""Project preserved envelope responses into the normalized raw.* tables.

The mapping from an endpoint key to a record type is intentionally explicit and
defensive: an unknown or non-record endpoint (candlesticks, orderbooks with no
dedicated event-contract table yet, tag lists, fee changes) is simply skipped,
never guessed. Every extractor tolerates both the list-envelope shape
(`{"markets": [...]}`) and the single-record shape (`{"market": {...}}`), and
skips records missing their identifier rather than raising.
"""
from __future__ import annotations

import json
from typing import Any, Callable

import psycopg

from capture import db


# --- watermark ---------------------------------------------------------------

CHECKPOINT_DDL = """
CREATE TABLE IF NOT EXISTS operations.projection_checkpoint (
    only_row      BOOLEAN PRIMARY KEY DEFAULT true CHECK (only_row),
    last_response_id BIGINT NOT NULL DEFAULT 0,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO operations.projection_checkpoint (only_row, last_response_id)
VALUES (true, 0) ON CONFLICT (only_row) DO NOTHING;
"""


def ensure_checkpoint(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(CHECKPOINT_DDL)


def _get_watermark(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT last_response_id FROM operations.projection_checkpoint WHERE only_row")
        row = cur.fetchone()
        return int(row[0]) if row else 0


def _set_watermark(conn: psycopg.Connection, value: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE operations.projection_checkpoint SET last_response_id = %s, updated_at = now() WHERE only_row",
            (value,),
        )


# --- record extraction + insertion ------------------------------------------

def _as_records(payload: Any, list_key: str, single_key: str | None) -> list[dict]:
    """Return the individual records from either a list-envelope, a bare array,
    or a single-record envelope."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        if isinstance(payload.get(list_key), list):
            return [r for r in payload[list_key] if isinstance(r, dict)]
        if single_key and isinstance(payload.get(single_key), dict):
            return [payload[single_key]]
        if isinstance(payload.get(single_key or list_key), list):
            return [r for r in payload[single_key or list_key] if isinstance(r, dict)]
        # a lone market/event object returned directly (e.g. /markets/{id})
        if payload.get("conditionId") or payload.get("ticker") or payload.get("id") or payload.get("event_ticker"):
            return [payload]
    return []


def _project_kalshi_market(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for m in _as_records(payload, "markets", "market"):
        if m.get("ticker"):
            db.insert_kalshi_market(conn, m, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_kalshi_event(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    mve = "multivariate" in endpoint_key
    for e in _as_records(payload, "events", "event"):
        if e.get("event_ticker"):
            if mve:
                e = {**e, "_mve": True}
            db.insert_kalshi_event(conn, e, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_kalshi_series(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for s in _as_records(payload, "series", "series"):
        if s.get("ticker"):
            db.insert_kalshi_series(conn, s, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_kalshi_trade(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for t in _as_records(payload, "trades", None):
        if t.get("trade_id") and t.get("ticker"):
            db.insert_kalshi_trade(conn, t, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_polymarket_market(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for m in _as_records(payload, "markets", None):
        if m.get("conditionId") or m.get("id"):
            db.insert_polymarket_market(conn, m, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_polymarket_event(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for e in _as_records(payload, "events", None):
        if e.get("id"):
            db.insert_polymarket_event(conn, e, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_polymarket_series(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    n = 0
    for s in _as_records(payload, "series", None):
        if s.get("id") or s.get("series_id"):
            db.insert_polymarket_series(conn, s, run_id=run_id, observed_at=observed_at); n += 1
    return n


def _project_polymarket_clob_book(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    p = params or {}
    token_id = p.get("token_id") or p.get("market")
    if token_id and isinstance(payload, dict):
        db.insert_polymarket_clob_book(conn, str(token_id), payload, run_id=run_id, observed_at=observed_at)
        return 1
    return 0


def _project_polymarket_price_history(conn, payload, params, endpoint_key, run_id, observed_at) -> int:
    # /prices-history keys the token as `market` (the ERC-1155 token id), not
    # `token_id`, and carries `fidelity`.
    p = params or {}
    token_id = p.get("market") or p.get("token_id")
    fidelity = p.get("fidelity")
    if token_id and isinstance(payload, dict):
        db.insert_polymarket_price_history(
            conn, str(token_id), payload, fidelity=fidelity, run_id=run_id, observed_at=observed_at)
        return 1
    return 0


Projector = Callable[..., int]


def _legacy_record_type(endpoint_key: str) -> Projector | None:
    """Frozen mapping used by ledger rows written before disposition tracking.

    Do not extend this function: future mappings belong in resolve_record_type.
    """
    ek = endpoint_key
    # Polymarket CLOB microstructure (identifier comes from request params).
    if ek == "polymarket.clob:GET:/book":
        return _project_polymarket_clob_book
    if ek == "polymarket.clob:GET:/prices-history":
        return _project_polymarket_price_history
    # Kalshi
    if ek.startswith("kalshi:GET:/markets/trades") or ek.startswith("kalshi:GET:/historical/trades"):
        return _project_kalshi_trade
    if ek.startswith("kalshi:GET:/markets") or ek.startswith("kalshi:GET:/historical/markets"):
        if "candlesticks" in ek:
            return None
        return _project_kalshi_market
    if ek.startswith("kalshi:GET:/events"):
        if "metadata" in ek or "fee_changes" in ek:
            return None
        return _project_kalshi_event
    if ek.startswith("kalshi:GET:/series"):
        if "fee_changes" in ek or "/events/" in ek or "/markets/" in ek:
            return None
        return _project_kalshi_series
    # Polymarket Gamma
    if ek.startswith("polymarket.gamma:GET:/markets"):
        return None if "/tags" in ek else _project_polymarket_market
    if ek.startswith("polymarket.gamma:GET:/events"):
        return None if "/tags" in ek else _project_polymarket_event
    if ek.startswith("polymarket.gamma:GET:/series"):
        return _project_polymarket_series
    return None


def resolve_record_type(endpoint_key: str) -> Projector | None:
    """Return the current mapping; extend this and bump PROJECTION_VERSION together."""
    return _legacy_record_type(endpoint_key)


# --- driver ------------------------------------------------------------------

# Commit (and advance the watermark) every COMMIT_EVERY responses so a full
# catch-up never opens one enormous transaction — it stays bounded and resumable.
COMMIT_EVERY = 200
# Increment whenever an endpoint mapping is added or extended. Unsupported
# responses from older mappings are then revisited without replaying others.
PROJECTION_VERSION = 1


def project_pending(
    conn: psycopg.Connection, *, batch_limit: int | None = None, commit_every: int = COMMIT_EVERY
) -> dict[str, int]:
    """Project each eligible response once, committing bounded, serialized batches.

    The durable per-response ledger handles transactions that commit out of ID
    order. The singleton row lock serializes workers, including manual runs.
    Projections and ledger entries commit together; failures roll back the batch.
    """
    if commit_every <= 0 or (batch_limit is not None and batch_limit <= 0):
        raise ValueError("projection batch limits must be positive")
    responses = 0
    records = 0
    while batch_limit is None or responses < batch_limit:
        limit = min(commit_every, batch_limit - responses) if batch_limit is not None else commit_every
        with conn.cursor() as cur:
            cur.execute("SELECT only_row FROM operations.projection_checkpoint WHERE only_row FOR UPDATE")
            if cur.fetchone() is None:
                raise RuntimeError("projection checkpoint is missing; apply database migrations")
            cur.execute(
                """
                SELECT r._id, r.endpoint_key, r.request_parameters, r.payload_json, r._run_id, r._observed_at, p.disposition
                FROM raw.endpoint_responses r
                LEFT JOIN operations.projected_responses p ON p.response_id = r._id
                WHERE r.http_status BETWEEN 200 AND 299 AND r.payload_json IS NOT NULL
                  AND (p.response_id IS NULL OR p.disposition = 'legacy'
                       OR (p.disposition = 'unsupported' AND p.projector_version < %s))
                ORDER BY r._id LIMIT %s
                """, (PROJECTION_VERSION, limit),
            )
            rows = cur.fetchall()
        if not rows:
            conn.commit()
            break
        for response_id, endpoint_key, params, payload, run_id, observed_at, old_disposition in rows:
            projector = resolve_record_type(endpoint_key)
            legacy_projected = old_disposition == "legacy" and _legacy_record_type(endpoint_key) is not None
            produced = 0
            if projector is not None and not legacy_projected:
                produced = projector(conn, payload, params, endpoint_key, run_id, observed_at)
                records += produced
            disposition = "projected" if legacy_projected or produced else "unsupported"
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO operations.projected_responses (response_id, disposition, projector_version)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (response_id) DO UPDATE
                    SET disposition = EXCLUDED.disposition,
                        projector_version = EXCLUDED.projector_version, projected_at = now()
                """, (response_id, disposition, PROJECTION_VERSION))
            responses += 1
        with conn.cursor() as cur:
            cur.execute("UPDATE operations.projection_checkpoint SET last_response_id = GREATEST(last_response_id, %s), updated_at = now() WHERE only_row", (rows[-1][0],))
        conn.commit()
    return {"responses": responses, "records": records}
