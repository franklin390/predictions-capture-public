#!/usr/bin/env python3
"""Fetch Kalshi OpenAPI, inventory every operation, and record contract diffs."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture import db
from capture.contracts import kalshi_openapi_contracts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec-url", default="https://docs.kalshi.com/openapi.yaml")
    parser.add_argument("--perps-spec-url", default="https://docs.kalshi.com/perps_openapi.yaml")
    args = parser.parse_args()
    response = httpx.get(args.spec_url, timeout=30)
    response.raise_for_status()
    perps_response = httpx.get(args.perps_spec_url, timeout=30)
    perps_response.raise_for_status()
    contracts = [
        *kalshi_openapi_contracts(yaml.safe_load(response.text), args.spec_url),
        *kalshi_openapi_contracts(
            yaml.safe_load(perps_response.text), args.perps_spec_url, endpoint_namespace="kalshi.perps",
        ),
    ]
    outcomes: dict[str, int] = {}
    with db.get_connection("kalshi") as conn:
        for contract in contracts:
            outcome = db.record_endpoint_contract(conn, contract)
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
    logging.info("recorded %d Kalshi operations: %s", len(contracts), outcomes)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())
