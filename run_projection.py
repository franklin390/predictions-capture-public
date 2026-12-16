#!/usr/bin/env python3
"""Project preserved envelope responses into the normalized raw.* tables.

    python run_projection.py                 # both sources, full catch-up
    python run_projection.py --only kalshi
    python run_projection.py --batch 5000    # bounded batch (for a scheduler tick)

The envelope (raw.endpoint_responses) remains the append-only preservation copy;
this fills raw.markets / events / series / trades / clob_books / price_history —
the read surface the detection layer and analytics consume — so reads no longer
contend with the capture write path. A per-response ledger ensures completed
responses are not projected twice; unsupported responses can be revisited when
the projection mapping version changes.
"""
from __future__ import annotations

import argparse
import logging
import sys

import psycopg

from capture import db
from capture.projection import project_pending

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("projection")


def run_source(source: str, batch_limit: int | None, drain: bool) -> dict[str, int]:
    # Own connection, NOT autocommit: project_pending commits in bounded chunks,
    # so a crash mid-run re-projects only the uncommitted tail next time.
    totals = {"responses": 0, "records": 0}
    with psycopg.connect(db.DATABASE_URLS[source], autocommit=False) as conn:
        while True:
            result = project_pending(conn, batch_limit=batch_limit)
            totals["responses"] += result["responses"]
            totals["records"] += result["records"]
            log.info("[%s] projected %d records from %d responses (running: %d)",
                     source, result["records"], result["responses"], totals["records"])
            # Stop when a bounded batch drained the backlog, or when not draining.
            if not drain or result["responses"] == 0 or not batch_limit:
                break
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=["kalshi", "polymarket"])
    parser.add_argument("--batch", type=int, default=None,
                        help="max envelope responses per bounded batch")
    parser.add_argument("--drain", action="store_true",
                        help="repeat bounded batches until the backlog is fully projected")
    args = parser.parse_args()

    sources = [args.only] if args.only else ["kalshi", "polymarket"]
    total = 0
    failed = False
    for source in sources:
        try:
            total += run_source(source, args.batch, args.drain)["records"]
        except Exception:  # noqa: BLE001 - a bad source shouldn't abort the other
            log.exception("[%s] projection failed", source)
            failed = True
    log.info("projection complete: %d records", total)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
