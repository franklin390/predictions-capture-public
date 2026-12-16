#!/usr/bin/env python3
"""Entrypoint for evidence-package generation over already-detected markets.

Reads market_detections + the frozen *_raw snapshots + the price/volume timeline
tables, and writes one self-contained, tamper-evident package per flagged market
(JSON + a markdown cover page under ./evidence/<jurisdiction>/), plus a row in
evidence_packages. Run it AFTER run_detection.py. Never touches the live APIs.

Usage:
    python run_evidence.py                              # every flagged market
    python run_evidence.py --classification prohibited  # only prohibited ones
    python run_evidence.py --out-dir /tmp/evidence      # where files land
"""
from __future__ import annotations

import argparse
import logging
import sys

from capture import db
from capture.detection.config import load_jurisdictions
from capture.evidence.runner import run_evidence

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("run_evidence")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=None, help="path to jurisdictions.yaml")
    parser.add_argument("--out-dir", default="evidence", help="directory for package files")
    parser.add_argument(
        "--classification",
        default=None,
        choices=["prohibited", "financial-referential", "needs-manual-review"],
        help="only build packages for markets with this classification",
    )
    args = parser.parse_args()

    jurisdictions = load_jurisdictions(args.config) if args.config else load_jurisdictions()

    n = 0
    try:
        for database in ("kalshi", "polymarket"):
            with db.get_connection(database) as conn:
                n += run_evidence(
                    conn,
                    out_root=args.out_dir,
                    jurisdictions=jurisdictions,
                    classification=args.classification,
                )
    except Exception:
        logger.exception("evidence run failed")
        return 1
    logger.info("evidence complete: %d packages generated in %s", n, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
