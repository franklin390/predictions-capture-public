#!/usr/bin/env python3
"""Run an explicit, bounded public-coverage batch and report its outcome."""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture import db  # noqa: E402
from capture.kalshi.catalog_capture import run_top_level_worker  # noqa: E402
from capture.kalshi.perps_capture import run_public_worker as run_perps_worker  # noqa: E402
from capture.polymarket.catalog_capture import run_public_worker as run_polymarket_worker  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("all", "kalshi", "kalshi-perps", "polymarket"), default="all")
    parser.add_argument("--max-tasks", type=int, default=10)
    args = parser.parse_args()
    if args.max_tasks < 1:
        parser.error("--max-tasks must be positive")

    workers = {
        "kalshi": ("kalshi", run_top_level_worker),
        "kalshi-perps": ("kalshi", run_perps_worker),
        "polymarket": ("polymarket", run_polymarket_worker),
    }
    selected = workers if args.source == "all" else {args.source: workers[args.source]}
    completed: dict[str, int] = {}
    for name, (database, worker) in selected.items():
        with db.get_connection(database) as conn:
            db.refresh_endpoint_execution_strategies(conn)
            completed[name] = worker(
                conn, worker_id=f"{socket.gethostname()}:manual-coverage:{name}", max_tasks=args.max_tasks,
            )
    print(json.dumps(completed, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
