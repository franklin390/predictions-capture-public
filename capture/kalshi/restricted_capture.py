"""Bounded, signed collection of Kalshi authenticated GET operations.

This worker is deliberately inert unless both a feature flag and valid runtime
credentials are configured. It never has code paths for mutating HTTP methods.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import db
from ..config import settings
from .client import KalshiAuthenticatedClient

logger = logging.getLogger(__name__)

SINGLETON_OPERATIONS = (
    "/portfolio/balance", "/portfolio/subaccounts/balances", "/portfolio/subaccounts/netting",
    "/portfolio/order_groups", "/portfolio/summary/total_resting_order_value",
    "/portfolio/target_balance_allocation",
)
CURSOR_OPERATIONS = (
    "/portfolio/positions", "/portfolio/orders", "/portfolio/fills", "/portfolio/settlements",
    "/portfolio/deposits", "/portfolio/withdrawals", "/portfolio/intra_exchange_instance_transfers",
    "/portfolio/subaccounts/transfers", "/historical/orders", "/historical/fills", "/historical/positions",
)
FANOUT_OPERATIONS = {
    "/portfolio/orders/{order_id}": ("/portfolio/orders", ("order_id", "id")),
    "/portfolio/orders/{order_id}/queue_position": ("/portfolio/orders", ("order_id", "id")),
    "/portfolio/order_groups/{order_group_id}": ("/portfolio/order_groups", ("order_group_id", "id")),
    "/portfolio/intra_exchange_instance_transfers/{transfer_id}": (
        "/portfolio/intra_exchange_instance_transfers", ("transfer_id", "id"),
    ),
}
FORECAST_TEMPLATE = "/series/{series_ticker}/events/{ticker}/forecast_percentile_history"


def _key(path: str) -> str:
    return f"kalshi:GET:{path}"


def _eligible(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT endpoint FROM operations.endpoint_registry WHERE capture_decision = 'captured' AND execution_scope = 'restricted'"
        )
        return {row[0] for row in cur.fetchall()}


def _walk_ids(payload: Any, candidates: tuple[str, ...]) -> set[str]:
    found: set[str] = set()
    if isinstance(payload, dict):
        for field in candidates:
            value = payload.get(field)
            if isinstance(value, (str, int)) and str(value):
                found.add(str(value))
        for value in payload.values():
            found.update(_walk_ids(value, candidates))
    elif isinstance(payload, list):
        for value in payload:
            found.update(_walk_ids(value, candidates))
    return found


def seed_restricted_tasks(conn) -> int:
    """Queue only bounded strategies whose required identifiers are known."""
    eligible = _eligible(conn)
    seeded = 0
    for path in (*SINGLETON_OPERATIONS, *CURSOR_OPERATIONS):
        if _key(path) in eligible:
            db.enqueue_capture_task(conn, endpoint_key=_key(path), priority=30)
            seeded += 1
    for child, (parent, candidates) in FANOUT_OPERATIONS.items():
        if _key(child) not in eligible:
            continue
        with conn.cursor() as cur:
            cur.execute(
                "SELECT payload_json FROM restricted_raw.endpoint_responses WHERE endpoint_key = %s AND http_status BETWEEN 200 AND 299 ORDER BY _id DESC LIMIT 200",
                (_key(parent),),
            )
            for row in cur.fetchall():
                for resource_id in _walk_ids(row[0], candidates):
                    db.enqueue_capture_task(conn, endpoint_key=_key(child), resource_key=resource_id, priority=60)
                    seeded += 1
    return seeded


def _execute_task(conn, task: db.CaptureTask, *, max_pages: int = 10) -> tuple[int, bool, dict[str, Any]]:
    template = task.endpoint_key.removeprefix("kalshi:GET:")
    if template not in {*SINGLETON_OPERATIONS, *CURSOR_OPERATIONS, *FANOUT_OPERATIONS}:
        raise ValueError(f"restricted endpoint has no approved execution strategy: {template}")
    path = template
    if "{" in path:
        if not task.resource_key:
            raise ValueError(f"restricted endpoint requires a resource key: {template}")
        parameter_name = path.split("{", 1)[1].split("}", 1)[0]
        path = path.replace("{" + parameter_name + "}", task.resource_key)
    run_id = db.log_run_start(conn, source="kalshi", resource=f"restricted:{template}")
    responses = 0
    try:
        with KalshiAuthenticatedClient(
            access_key_id=settings.kalshi_access_key_id,
            private_key_pem_base64=settings.kalshi_private_key_pem_base64,
            response_observer=db.response_observer(conn, run_id, storage_schema="restricted_raw"),
        ) as client:
            if template in CURSOR_OPERATIONS:
                params = {**task.request_parameters, **task.checkpoint}
                for page in client.iter_restricted_pages(path, params=params):
                    responses += 1
                    cursor = page.get("cursor") or None
                    if not cursor:
                        db.log_run_finish(conn, run_id, rows_written=responses)
                        return responses, True, {}
                    if responses >= max_pages:
                        db.log_run_finish(conn, run_id, rows_written=responses)
                        return responses, False, {"cursor": cursor}
            else:
                client.get_restricted(path, params=task.request_parameters)
                responses = 1
        db.log_run_finish(conn, run_id, rows_written=responses)
        return responses, True, {}
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=responses, error=str(exc))
        raise


def run_restricted_worker(conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(minutes=15)) -> int:
    """Run signed reads only when explicitly enabled and credentialed."""
    if not settings.restricted_capture_enabled:
        logger.info("Kalshi restricted capture disabled by RESTRICTED_CAPTURE_ENABLED")
        return 0
    if not settings.has_kalshi_restricted_credentials:
        logger.warning("Kalshi restricted capture disabled because credentials are unavailable or invalid")
        return 0
    db.recover_stale_runs(conn)
    seed_restricted_tasks(conn)
    completed = 0
    for _ in range(max_tasks):
        task = db.claim_capture_task(
            conn, worker_id=worker_id, execution_scope="restricted", endpoint_prefix="kalshi:"
        )
        if task is None:
            break
        if not task.endpoint_key.startswith("kalshi:GET:"):
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=False,
                                   next_attempt_at=datetime.now(timezone.utc) + timedelta(hours=1),
                                   error="restricted Kalshi worker refuses non-Kalshi GET task")
            continue
        try:
            _responses, complete, checkpoint = _execute_task(conn, task)
        except Exception as exc:  # noqa: BLE001
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=False,
                                   next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=5), error=str(exc))
            logger.exception("restricted Kalshi task failed: %s", task.endpoint_key)
        else:
            db.finish_capture_task(conn, task_id=task.task_id, worker_id=worker_id, success=True,
                                   next_attempt_at=datetime.now(timezone.utc) + (cadence if complete else timedelta()),
                                   checkpoint=checkpoint, terminal=complete)
            completed += 1
    return completed
