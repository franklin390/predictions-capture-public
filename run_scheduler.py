#!/usr/bin/env python3
"""Run one bounded, resumable public-endpoint capture batch.

This intentionally exits after a batch.  Invoke it from Task Scheduler, cron,
or a container scheduler; PostgreSQL owns the durable task state, leases and
next-run timestamps, so a stopped worker can safely resume later.
"""
from __future__ import annotations

import argparse
import logging
import socket
import sys

from capture import db
from capture.kalshi.catalog_capture import run_top_level_worker
from capture.polymarket.catalog_capture import run_public_worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["kalshi", "polymarket"], default="kalshi")
    parser.add_argument("--max-tasks", type=int, default=25)
    args = parser.parse_args()
    if args.max_tasks < 1:
        parser.error("--max-tasks must be positive")
    worker_id = f"{socket.gethostname()}:{args.source}"
    try:
        with db.get_connection(args.source) as conn:
            worker = run_top_level_worker if args.source == "kalshi" else run_public_worker
            completed = worker(conn, worker_id=worker_id, max_tasks=args.max_tasks)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("scheduler batch failed")
        return 1
    logging.getLogger(__name__).info("completed %d %s tasks", completed, args.source)
    return 0


if __name__ == "__main__":
    sys.exit(main())
