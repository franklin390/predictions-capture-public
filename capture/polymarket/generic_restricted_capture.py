"""Capture no-input Polymarket GETs on documented auxiliary hosts.

The public Gamma and CLOB market collectors keep their specialised pagination
and fan-out adapters. This worker covers every remaining documented GET that
has no required request input. Responses use ``restricted_raw`` because the
documentation does not establish a public data classification for these hosts.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from .. import db
from ..config import settings
from ..http_read_client import GenericReadClient

logger = logging.getLogger(__name__)


def seed_restricted_generic_tasks(conn) -> int:
    """Queue only no-input registry operations supported by the generic client."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT registry.endpoint
            FROM operations.endpoint_registry registry
            JOIN operations.endpoint_execution_strategies strategy
              ON strategy.endpoint_key = registry.endpoint
            WHERE registry.capture_decision = 'captured'
              AND registry.execution_scope = 'restricted'
              AND registry.endpoint LIKE 'polymarket.%:GET:%'
              AND strategy.strategy_kind = 'restricted_get'
              AND strategy.required_inputs = '["configuration:restricted_capture_enabled"]'::jsonb
            ORDER BY registry.endpoint
            """
        )
        endpoints = [row[0] for row in cur.fetchall()]
    for endpoint_key in endpoints:
        db.enqueue_capture_task(conn, endpoint_key=endpoint_key, priority=110)
    return len(endpoints)


def _registry_target(conn, endpoint_key: str) -> tuple[str, str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT host, path_template
            FROM operations.endpoint_registry registry
            JOIN operations.endpoint_execution_strategies strategy
              ON strategy.endpoint_key = registry.endpoint
            WHERE registry.endpoint = %s
              AND strategy.strategy_kind = 'restricted_get'
              AND strategy.required_inputs = '["configuration:restricted_capture_enabled"]'::jsonb
            """,
            (endpoint_key,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"generic restricted task is not registry-approved: {endpoint_key}")
    return row[0], row[1]


def _execute_task(conn, task: db.CaptureTask) -> int:
    host, path = _registry_target(conn, task.endpoint_key)
    run_id = db.log_run_start(conn, source="polymarket", resource=f"restricted-generic:{path}")
    try:
        with GenericReadClient(
            host=host, endpoint_key=task.endpoint_key,
            response_observer=db.response_observer(conn, run_id, storage_schema="restricted_raw"),
        ) as client:
            client.get(path, parameters=task.request_parameters)
        db.log_run_finish(conn, run_id, rows_written=1)
        return 1
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=0, error=str(exc))
        raise


def run_restricted_generic_worker(
    conn, *, worker_id: str, max_tasks: int = 25, cadence: timedelta = timedelta(hours=1)
) -> int:
    """Run only explicitly enabled generic GETs; no auth material is supplied."""
    if not settings.restricted_capture_enabled:
        logger.info("Polymarket generic restricted capture disabled by RESTRICTED_CAPTURE_ENABLED")
        return 0
    db.recover_stale_runs(conn)
    seed_restricted_generic_tasks(conn)
    completed = 0
    for prefix in ("polymarket.clob:", "polymarket.other:"):
        for _ in range(max_tasks):
            task = db.claim_capture_task(
                conn, worker_id=worker_id, execution_scope="restricted", endpoint_prefix=prefix,
            )
            if task is None:
                break
            try:
                _execute_task(conn, task)
            except Exception as exc:  # noqa: BLE001
                db.finish_capture_task(
                    conn, task_id=task.task_id, worker_id=worker_id, success=False,
                    next_attempt_at=datetime.now(timezone.utc) + timedelta(hours=6), error=str(exc),
                )
                logger.info("restricted generic GET unavailable: %s", task.endpoint_key)
            else:
                db.finish_capture_task(
                    conn, task_id=task.task_id, worker_id=worker_id, success=True,
                    next_attempt_at=datetime.now(timezone.utc) + cadence,
                )
                completed += 1
    return completed
