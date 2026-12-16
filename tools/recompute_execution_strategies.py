#!/usr/bin/env python3
"""Refresh local endpoint readiness without contacting either provider."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capture import db  # noqa: E402


def main() -> int:
    for source in ("kalshi", "polymarket"):
        with db.get_connection(source) as conn:
            print(f"{source}: refreshed {db.refresh_endpoint_execution_strategies(conn)} execution strategies")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
