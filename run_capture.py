#!/usr/bin/env python3
"""Entrypoint for a full capture run against both platforms.

Usage:
    python run_capture.py            # both platforms
    python run_capture.py --only kalshi
    python run_capture.py --only polymarket
    python run_capture.py --init-schema   # apply schema.sql first (idempotent)

Wire this into cron / a systemd timer / a scheduled cloud function for
periodic polling. Nothing here needs Databricks, a queue, or an orchestrator
at this stage — it's a single Python process making a few thousand HTTP
requests and writing rows. Reach for something heavier only once this is
provably too slow for the polling interval you actually need.
"""
from __future__ import annotations

import argparse
import logging
import sys

from capture import db
from capture.kalshi import capture as kalshi_capture
from capture.polymarket import capture as polymarket_capture

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("run_capture")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=["kalshi", "polymarket"], default=None)
    parser.add_argument(
        "--init-schema",
        action="store_true",
        help="deprecated: Docker bootstrap creates kalshi and polymarket on a new volume",
    )
    args = parser.parse_args()

    if args.init_schema:
        logger.info("schema bootstrap is performed by db/init on a clean PostgreSQL volume")

    try:
        if args.only in (None, "kalshi"):
            with db.get_connection("kalshi") as conn:
                kalshi_capture.run_full_capture(conn)
        if args.only in (None, "polymarket"):
            with db.get_connection("polymarket") as conn:
                polymarket_capture.run_full_capture(conn)
    except Exception:
        logger.exception("capture run failed")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
