"""Registry-driven public collection for Kalshi Perpetuals REST GETs."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db
from .client import KalshiClient

logger = logging.getLogger(__name__)

NAMESPACE = "kalshi.perps"
PUBLIC_INPUT_POLICY_VERSION = "public-v1"
FANOUT_POLICY_VERSION = "public-v3"
CANDLE_WINDOW = timedelta(days=7)
CANDLE_PERIOD_MINUTES = 60
FANOUT_RESPONSE_LIMIT = 1
FANOUT_OPERATIONS = {
    "/margin/markets/{ticker}": ("/margin/markets", ("ticker",)),
    "/margin/markets/{ticker}/candlesticks": ("/margin/markets", ("ticker",)),
    "/margin/markets/{ticker}/orderbook": ("/margin/markets", ("ticker",)),
}
FANOUT_QUERY_OPERATIONS = ("/margin/funding_rates/estimate", "/margin/trades")


def _key(path: str) -> str:
    return f"{NAMESPACE}:GET:{path}"


def _eligible_roots(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT registry.endpoint
            FROM operations.endpoint_registry registry
            JOIN operations.endpoint_execution_strategies strategy
              ON strategy.endpoint_key = registry.endpoint
            WHERE registry.endpoint LIKE 'kalshi.perps:GET:%'
              AND registry.capture_decision = 'captured'
              AND strategy.readiness = 'ready'
            """
        )
        return {row[0] for row in cur.fetchall()}


def _captured_endpoints(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT endpoint FROM operations.endpoint_registry WHERE endpoint LIKE 'kalshi.perps:GET:%' AND capture_decision = 'captured'"
        )
        return {row[0] for row in cur.fetchall()}


def _disable_legacy_unparameterized_tasks(conn) -> None:
    """Disable stale pre-fan-out tasks that cannot form a valid public URL.

    Earlier development builds could enqueue these parameterized endpoints
    before their market-ticker fan-out existed. They contain no source ID, so
    retrying them can only produce a 400. A fresh database never creates them;
    this narrow repair preserves the old task as an audit record.
    """
    invalid = [_key(path) for path in (*FANOUT_OPERATIONS, *FANOUT_QUERY_OPERATIONS)]
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE operations.capture_tasks
            SET status = 'disabled', lease_owner = NULL, lease_expires_at = NULL,
                last_error = COALESCE(last_error, 'Disabled legacy task without source-derived ticker.')
            WHERE endpoint_key = ANY(%s)
              AND resource_key = ''
              AND request_parameters = '{}'::jsonb
              AND status <> 'leased'
            """,
            (invalid,),
        )


def seed_public_tasks(conn) -> int:
    """Queue each documented no-input Perpetuals GET from the execution ledger."""
    seeded = 0
    for endpoint_key in _eligible_roots(conn):
        path = endpoint_key.split(":GET:", 1)[1]
        if path not in FANOUT_OPERATIONS and path not in FANOUT_QUERY_OPERATIONS:
            db.enqueue_capture_task(conn, endpoint_key=endpoint_key, priority=45)
            seeded += 1
    return seeded


def _values(payload: Any, fields: tuple[str, ...]) -> set[str]:
    """Read ticker values only from the immediate markets catalogue."""
    records = payload if isinstance(payload, list) else [
        record for value in payload.values() if isinstance(payload, dict) and isinstance(value, list)
        for record in value if isinstance(record, dict)
    ] if isinstance(payload, dict) else []
    return {
        str(record[field])
        for record in records
        for field in fields
        if isinstance(record.get(field), (str, int)) and str(record[field])
    }


def _candle_parameters(now: datetime | None = None) -> dict[str, int]:
    end = int((now or datetime.now(timezone.utc)).timestamp())
    return {
        "start_ts": end - int(CANDLE_WINDOW.total_seconds()),
        "end_ts": end,
        "period_interval": CANDLE_PERIOD_MINUTES,
    }


def seed_fanout_tasks(conn) -> int:
    """Derive ticker-specific public reads from stored Perpetuals market pages."""
    seeded = 0
    captured = _captured_endpoints(conn)
    parent = "/margin/markets"
    parent_key = _key(parent)
    checkpoint_key = f"{parent_key}:fanout:{FANOUT_POLICY_VERSION}"
    for response_id, payload in db.unprocessed_fanout_responses(
        conn, parent_endpoint_key=parent_key, checkpoint_key=checkpoint_key,
        limit=FANOUT_RESPONSE_LIMIT, latest_first=True,
    ):
        tickers = _values(payload, ("ticker",))
        for ticker in tickers:
            for child, (configured_parent, _fields) in FANOUT_OPERATIONS.items():
                if configured_parent != parent or _key(child) not in captured:
                    continue
                parameters: dict[str, Any] = {}
                if child.endswith("/candlesticks"):
                    parameters = _candle_parameters()
                db.enqueue_capture_task(
                    conn, endpoint_key=_key(child), resource_key=ticker,
                    request_parameters=parameters, priority=65,
                )
                seeded += 1
            for child in FANOUT_QUERY_OPERATIONS:
                if _key(child) not in captured:
                    continue
                parameters = {"ticker": ticker}
                if child == "/margin/trades":
                    parameters["limit"] = 1000
                db.enqueue_capture_task(
                    conn, endpoint_key=_key(child), resource_key=ticker,
                    request_parameters=parameters, priority=70,
                )
                seeded += 1
        db.advance_fanout_checkpoint(
            conn, parent_endpoint_key=parent_key, response_id=response_id,
            checkpoint_key=checkpoint_key,
        )
    return seeded


def _execute_task(conn, task: db.CaptureTask, *, max_pages: int = 10) -> tuple[int, bool, dict[str, Any]]:
    if not task.endpoint_key.startswith(f"{NAMESPACE}:GET:"):
        raise ValueError(f"not a Kalshi Perpetuals GET task: {task.endpoint_key}")
    template = task.endpoint_key.removeprefix(f"{NAMESPACE}:GET:")
    path = template.replace("{ticker}", task.resource_key)
    if "{" in path:
        raise ValueError(f"unresolved Perpetuals task parameter: {template}")
    run_id = db.log_run_start(conn, source="kalshi", resource=f"perps:{template}")
    responses = 0
    try:
        with KalshiClient(
            endpoint_namespace=NAMESPACE,
            response_observer=db.response_observer(conn, run_id, endpoint_key_override=task.endpoint_key),
        ) as client:
            query = {**task.request_parameters, **task.checkpoint}
            while True:
                page = client.get_public(path, params=query)
                responses += 1
                cursor = page.get("cursor") if isinstance(page, dict) else None
                if not cursor:
                    db.log_run_finish(conn, run_id, rows_written=responses)
                    return responses, True, {}
                if responses >= max_pages:
                    db.log_run_finish(conn, run_id, rows_written=responses)
                    return responses, False, {"cursor": cursor}
                query = {**task.request_parameters, "cursor": cursor}
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=responses, error=str(exc))
        raise


def run_public_worker(
    conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(minutes=15)
) -> int:
    db.recover_stale_runs(conn)
    _disable_legacy_unparameterized_tasks(conn)
    seed_public_tasks(conn)
    seed_fanout_tasks(conn)
    db.prioritize_unobserved_endpoint_tasks(conn, endpoint_prefix=f"{NAMESPACE}:")
    completed = 0
    for _ in range(max_tasks):
        task = db.claim_capture_task(
            conn, worker_id=worker_id, execution_scope="public", endpoint_prefix=f"{NAMESPACE}:"
        )
        if task is None:
            break
        try:
            _responses, complete, checkpoint = _execute_task(conn, task)
        except Exception as exc:  # noqa: BLE001
            db.finish_capture_task(
                conn, task_id=task.task_id, worker_id=worker_id, success=False,
                next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=5), error=str(exc),
            )
            logger.exception("Kalshi Perpetuals task failed: %s", task.endpoint_key)
        else:
            db.finish_capture_task(
                conn, task_id=task.task_id, worker_id=worker_id, success=True,
                next_attempt_at=datetime.now(timezone.utc) + (cadence if complete else timedelta()),
                checkpoint=checkpoint, terminal=complete,
            )
            completed += 1
    return completed
