#!/usr/bin/env python3
"""Entrypoint for a detection/classification pass over already-captured data.

Reads the latest snapshot of each market/event from the *_raw tables, matches
against the entity lists in jurisdictions.yaml, and writes match or no-match
states to compliance.detections. Run after capture has landed some rows — it never
touches the live APIs itself.

Usage:
    python run_detection.py                         # all jurisdictions in the config
    python run_detection.py --jurisdiction BR       # just one
    python run_detection.py --config other.yaml     # a different entity list
"""
from __future__ import annotations

import argparse
import logging
import sys

from capture import db
from capture.detection.config import load_jurisdictions
from capture.detection.runner import run_detection

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("run_detection")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=None, help="path to jurisdictions.yaml")
    parser.add_argument("--jurisdiction", default=None, help="limit to one jurisdiction code")
    args = parser.parse_args()

    jurisdictions = (
        load_jurisdictions(args.config) if args.config else load_jurisdictions()
    )
    if args.jurisdiction:
        if args.jurisdiction not in jurisdictions:
            logger.error("jurisdiction %r not in config (have: %s)", args.jurisdiction, ", ".join(jurisdictions))
            return 2
        jurisdictions = {args.jurisdiction: jurisdictions[args.jurisdiction]}

    written = 0
    source_groups = {
        "kalshi": ("kalshi_market", "kalshi_event"),
        "polymarket": ("polymarket_market", "polymarket_event"),
    }
    try:
        for database, sources in source_groups.items():
            with db.get_connection(database) as conn:
                written += run_detection(conn, jurisdictions=jurisdictions, sources=sources)
    except Exception:
        logger.exception("detection run failed")
        return 1
    logger.info("detection complete: %d hits written", written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
