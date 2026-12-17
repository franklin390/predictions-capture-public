#!/usr/bin/env python3
"""Snapshot Polymarket's official API documentation index for drift detection."""
from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture import db  # noqa: E402
from capture.contracts import polymarket_documentation_contracts, polymarket_documentation_index_contract  # noqa: E402

INDEX_URL = "https://docs.polymarket.com/llms.txt"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


def discover_index_texts(client: httpx.Client, index_text: str) -> list[str]:
    """Follow bounded English API indexes on the official documentation host."""
    texts = [index_text]
    seen: set[str] = set()
    pending = [index_text]
    while pending:
        text = pending.pop()
        for url in re.findall(r"\[[^\]]+\]\((https://docs\.polymarket\.com/[^)]+)\)", text):
            parsed = urlparse(url)
            if (not parsed.path.startswith("/_llms/en/api-reference")
                    or not parsed.path.endswith(".txt") or parsed.query or parsed.fragment or url in seen):
                continue
            if len(seen) >= 20:
                raise RuntimeError("too many Polymarket documentation indexes")
            seen.add(url)
            response = client.get(url)
            response.raise_for_status()
            texts.append(response.text)
            pending.append(response.text)
    return texts


def main() -> int:
    response = httpx.get(INDEX_URL, timeout=30, headers={"User-Agent": "prediction-capture/0.1"})
    response.raise_for_status()
    pages: dict[str, str] = {}
    with httpx.Client(timeout=30, headers={"User-Agent": "prediction-capture/0.1"}) as client:
        index_texts = discover_index_texts(client, response.text)
        contract = polymarket_documentation_index_contract("\n".join(index_texts), INDEX_URL)
        links = contract.document["documents"]
        if not links or len(links) > 500:
            raise RuntimeError(f"unexpected Polymarket documentation page count: {len(links)}")
        for link in links:
            page = client.get(link)
            if page.is_success:
                pages[link] = page.text
            else:
                logging.warning("could not fetch %s: HTTP %s", link, page.status_code)
    operations = polymarket_documentation_contracts(pages)
    if not operations:
        raise RuntimeError("no Polymarket REST operations extracted from documentation")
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
