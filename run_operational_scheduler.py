#!/usr/bin/env python3
"""Run bounded capture workers and contract checks on durable local cadences.

This process is deliberately small: Postgres, rather than this loop, owns task
leases, retries and pagination checkpoints. A restart therefore loses no work.
It never starts an upstream WebSocket or performs a mutating HTTP request.
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from capture import db
from capture.kalshi.catalog_capture import run_top_level_worker
from capture.kalshi.perps_capture import run_public_worker as run_kalshi_perps_public_worker
from capture.kalshi.restricted_capture import run_restricted_worker
from capture.polymarket.catalog_capture import run_public_worker
from capture.polymarket.generic_restricted_capture import run_restricted_generic_worker
from capture.polymarket.restricted_capture import run_restricted_worker as run_polymarket_restricted_worker

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


def _positive_env(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def run_capture_batches(max_tasks: int) -> dict[str, int]:
    """Run one bounded lease batch per source; one failure never blocks another."""
    completed: dict[str, int] = {}
    for source, worker in (("kalshi", run_top_level_worker), ("polymarket", run_public_worker)):
        try:
            with db.get_connection(source) as conn:
                db.refresh_endpoint_execution_strategies(conn)
                completed[source] = worker(
                    conn, worker_id=f"{socket.gethostname()}:periodic:{source}", max_tasks=max_tasks,
                )
        except Exception:  # noqa: BLE001
            logger.exception("%s periodic capture batch failed", source)
            completed[source] = 0
    try:
        with db.get_connection("kalshi") as conn:
            db.refresh_endpoint_execution_strategies(conn)
            completed["kalshi_perps"] = run_kalshi_perps_public_worker(
                conn, worker_id=f"{socket.gethostname()}:periodic:kalshi-perps", max_tasks=max_tasks,
            )
    except Exception:  # noqa: BLE001
        logger.exception("kalshi Perpetuals periodic capture batch failed")
        completed["kalshi_perps"] = 0
    try:
        with db.get_connection("kalshi") as conn:
            completed["kalshi_restricted"] = run_restricted_worker(
                conn, worker_id=f"{socket.gethostname()}:periodic:kalshi-restricted", max_tasks=max_tasks,
            )
    except Exception:  # noqa: BLE001
        logger.exception("kalshi restricted periodic capture batch failed")
        completed["kalshi_restricted"] = 0
    try:
        with db.get_connection("polymarket") as conn:
            completed["polymarket_restricted"] = run_polymarket_restricted_worker(
                conn, worker_id=f"{socket.gethostname()}:periodic:polymarket-restricted", max_tasks=max_tasks,
            )
    except Exception:  # noqa: BLE001
        logger.exception("polymarket restricted periodic capture batch failed")
        completed["polymarket_restricted"] = 0
    try:
        with db.get_connection("polymarket") as conn:
            completed["polymarket_restricted_generic"] = run_restricted_generic_worker(
                conn, worker_id=f"{socket.gethostname()}:periodic:polymarket-restricted-generic", max_tasks=max_tasks,
            )
    except Exception:  # noqa: BLE001
        logger.exception("polymarket generic restricted periodic capture batch failed")
        completed["polymarket_restricted_generic"] = 0
    return completed


def run_projection_batches(batch_limit: int) -> dict[str, int]:
    """Project newly-preserved envelope responses into the normalized raw.*
    tables (the read surface for detection + analytics). Bounded per cycle so it
    keeps pace without ever blocking the capture write path. One source failing
    never blocks the other."""
    import psycopg
    from capture.projection import project_pending

    projected: dict[str, int] = {}
    for source in ("kalshi", "polymarket"):
        try:
            with psycopg.connect(db.DATABASE_URLS[source], autocommit=False) as conn:
                projected[source] = project_pending(conn, batch_limit=batch_limit)["records"]
        except Exception:  # noqa: BLE001
            logger.exception("%s projection batch failed", source)
            projected[source] = 0
    return projected


def run_contract_sync(source: str) -> bool:
    """Run one official-documentation synchronizer in a subprocess for isolation."""
    script = "tools/sync_kalshi_contracts.py" if source == "kalshi" else "tools/sync_polymarket_documentation.py"
    try:
        subprocess.run([sys.executable, script], cwd=ROOT, check=True, timeout=900)
    except (OSError, subprocess.SubprocessError):
        logger.exception("%s contract synchronization failed", source)
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run a single bounded capture cycle and exit")
    parser.add_argument("--skip-contracts", action="store_true", help="do not run documentation synchronizers")
    args = parser.parse_args()
    capture_interval = _positive_env("CAPTURE_INTERVAL_SECONDS", 30)
    contract_interval = _positive_env("CONTRACT_SYNC_INTERVAL_SECONDS", 86400)
    max_tasks = _positive_env("CAPTURE_MAX_TASKS", 1)
    projection_batch = _positive_env("PROJECTION_MAX_RESPONSES", 2000)
    next_contract = {source: datetime.now(timezone.utc) for source in ("kalshi", "polymarket")}

    while True:
        completed = run_capture_batches(max_tasks)
        logger.info("periodic capture completed: %s", completed)
        projected = run_projection_batches(projection_batch)
        logger.info("periodic projection completed: %s", projected)
        now = datetime.now(timezone.utc)
        if not args.skip_contracts:
            for source, due_at in next_contract.items():
                if now >= due_at:
                    run_contract_sync(source)
                    next_contract[source] = datetime.now(timezone.utc) + timedelta(seconds=contract_interval)
        if args.once:
            return 0
        time.sleep(capture_interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
