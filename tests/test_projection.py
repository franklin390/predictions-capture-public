"""Unit tests for the envelope -> normalized-table projector.

No Postgres here (same wall the README documents), so a fake cursor verifies:
the endpoint->record-type routing, the list/single/array extraction, and that
project_pending explodes an envelope batch into the right insert_* calls and
advances the watermark. The JSONB round-trip is exercised against real Postgres
by the backfill described in run_projection.py.
"""
from __future__ import annotations

import json
from typing import Any

from capture.projection import projector as P


# --- routing -----------------------------------------------------------------

def test_resolve_record_type_routing() -> None:
    assert P.resolve_record_type("kalshi:GET:/markets") is P._project_kalshi_market
    assert P.resolve_record_type("kalshi:GET:/markets/{ticker}") is P._project_kalshi_market
    assert P.resolve_record_type("kalshi:GET:/markets/trades") is P._project_kalshi_trade
    assert P.resolve_record_type("kalshi:GET:/events") is P._project_kalshi_event
    assert P.resolve_record_type("kalshi:GET:/events/multivariate") is P._project_kalshi_event
    assert P.resolve_record_type("kalshi:GET:/series") is P._project_kalshi_series
    assert P.resolve_record_type("polymarket.gamma:GET:/markets/keyset") is P._project_polymarket_market
    assert P.resolve_record_type("polymarket.gamma:GET:/events/keyset") is P._project_polymarket_event
    assert P.resolve_record_type("polymarket.clob:GET:/book") is P._project_polymarket_clob_book
    # non-record / unknown endpoints are skipped, never guessed
    assert P.resolve_record_type("kalshi:GET:/markets/candlesticks") is None
    assert P.resolve_record_type("polymarket.gamma:GET:/markets/{id}/tags") is None
    assert P.resolve_record_type("kalshi.perps:GET:/margin/trades") is None
    assert P.resolve_record_type("kalshi:GET:/exchange/status") is None


def test_as_records_handles_list_single_and_array() -> None:
    assert P._as_records({"markets": [{"ticker": "A"}, {"ticker": "B"}]}, "markets", "market") == \
        [{"ticker": "A"}, {"ticker": "B"}]
    assert P._as_records({"market": {"ticker": "A"}}, "markets", "market") == [{"ticker": "A"}]
    assert P._as_records([{"conditionId": "x"}], "markets", None) == [{"conditionId": "x"}]
    assert P._as_records({"conditionId": "x"}, "markets", None) == [{"conditionId": "x"}]
    assert P._as_records({"nope": 1}, "markets", "market") == []


# --- driver with a fake cursor ----------------------------------------------

class FakeCursor:
    def __init__(self, conn: "FakeConn") -> None:
        self.conn = conn

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.conn.calls.append((sql, params))
        s = sql.strip()
        if s.startswith("SELECT only_row"):
            self.conn._fetchone = (True,)
        elif "FROM raw.endpoint_responses" in s:
            self.conn._fetchall = [row for row in self.conn.rows if row[0] not in self.conn.projected][:params[1]]
        elif "INSERT INTO operations.projected_responses" in s:
            self.conn.projected.add(params[0])
        else:
            self.conn._fetchone = None

    def fetchone(self):
        return self.conn._fetchone

    def fetchall(self):
        return self.conn._fetchall


class FakeConn:
    def __init__(self, rows: list[tuple], watermark: int = 0) -> None:
        self.rows = rows
        self.watermark = watermark
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._fetchone = None
        self._fetchall: list[tuple] = []
        self.commits = 0
        self.projected: set[int] = set()

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1


def test_project_pending_explodes_and_advances_watermark() -> None:
    # two envelope rows: a Polymarket keyset page (2 markets) + a Kalshi events page (1 event)
    rows = [
        (10, "polymarket.gamma:GET:/markets/keyset", {},
         {"markets": [{"conditionId": "c1"}, {"conditionId": "c2"}]}, 1, None, None),
        (11, "kalshi:GET:/events", {}, {"events": [{"event_ticker": "E1"}]}, 1, None, None),
        (12, "kalshi.perps:GET:/margin/trades", {}, {"trades": [{"trade_id": "t"}]}, 1, None, None),  # skipped
    ]
    conn = FakeConn(rows, watermark=9)
    result = P.project_pending(conn)  # type: ignore[arg-type]

    assert result == {"responses": 3, "records": 3}  # 2 pm markets + 1 kalshi event
    inserts = [sql for sql, _ in conn.calls]
    assert any("INSERT INTO raw.markets" in s for s in inserts)
    assert any("INSERT INTO raw.events" in s for s in inserts)
    assert not any("raw.trades" in s for s in inserts)  # perps skipped
    # watermark advanced to the max _id seen
    assert any("UPDATE operations.projection_checkpoint" in s and p == (12,)
               for s, p in conn.calls)
    assert conn.projected == {10, 11, 12}
    assert conn.commits == 2  # one batch, then release the empty-batch lock
