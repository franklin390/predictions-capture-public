#!/usr/bin/env python3
"""Snapshot Polymarket's official API documentation index for drift detection."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture import db  # noqa: E402
from capture.contracts import polymarket_documentation_contracts, polymarket_documentation_index_contract  # noqa: E402

INDEX_URL = "https://docs.polymarket.com/llms.txt"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> int:
    response = httpx.get(INDEX_URL, timeout=30, headers={"User-Agent": "prediction-capture/0.1"})
    response.raise_for_status()
    contract = polymarket_documentation_index_contract(response.text, INDEX_URL)
    links = contract.document["documents"]
    pages: dict[str, str] = {}
    with httpx.Client(timeout=30, headers={"User-Agent": "prediction-capture/0.1"}) as client:
        for link in links:
            page = client.get(link)
            if page.is_success:
                pages[link] = page.text
            else:
                logging.warning("could not fetch %s: HTTP %s", link, page.status_code)
    operations = polymarket_documentation_contracts(pages)
    with db.get_connection("polymarket") as conn:
        change = db.record_endpoint_contract(conn, contract)
        changes = [db.record_endpoint_contract(conn, operation) for operation in operations]
    logging.info(
        "Polymarket documentation index: %s (%d pages, %d REST operations: %s)",
        change, len(links), len(operations), {kind: changes.count(kind) for kind in sorted(set(changes))},
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
