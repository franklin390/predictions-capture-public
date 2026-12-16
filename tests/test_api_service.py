"""Service-layer query tests. A fake cursor returns canned result sets in order,
so the SQL shaping is verified without Postgres.
"""
from __future__ import annotations

from capture.api import service


class FakeCursor:
    """Returns preset result sets, one per execute() call, in order."""

    def __init__(self, results: list) -> None:
        self._results = list(results)
        self._last: list = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc) -> None:
        pass

    def execute(self, sql: str, params=None) -> None:
        self._last = self._results.pop(0) if self._results else []

    def fetchall(self) -> list:
        return self._last

    def fetchone(self):
        return self._last[0] if self._last else None


class FakeConn:
    def __init__(self, results: list) -> None:
        self._results = results

    def cursor(self) -> FakeCursor:
        return FakeCursor(self._results)


def test_summary_shapes_live_ingestion_and_compliance_queries() -> None:
    conn = FakeConn([
        [("BR", "prohibited", 4), ("BR", "financial-referential", 1)],  # by class
        [(9,)],                                                          # evidence count
        [("events", 1234), ("markets", 99)],                           # endpoint counters
        [("markets", "t0", "t1", 120, None, "succeeded", "t1")],      # last runs
        [(1024, "t2")],                                                  # size + timestamp
    ])
    out = service.summary(conn, "kalshi")
    assert out["detections_by_classification"][0] == {
        "jurisdiction": "BR", "classification": "prohibited", "markets": 4
    }
    assert out["evidence_packages_total"] == 9
    assert out["raw_snapshots"][0] == {"source": "kalshi", "resource": "events", "snapshots": 1234}
    assert out["last_runs"][0]["rows_written"] == 120
    assert out["database_size_bytes"] == 1024


def test_endpoint_observability_shapes_current_status_and_history() -> None:
    conn = FakeConn([
        [("markets", "t0", "t1", "succeeded", 120, None, "t1", 3, 3, 0, 220)],
        [("t0", 120, 1, 0)],
        [("markets", "t0", 120, 1, 0)],
    ])
    out = service.endpoint_observability(conn, "kalshi")
    assert out["source"] == "kalshi"
    assert out["hours"] == 168
    assert out["endpoints"][0]["endpoint"] == "markets"
    assert out["endpoints"][0]["snapshots"] == 220
    assert out["history"][0] == {
        "source": "kalshi", "bucket": "t0",
        "snapshots": 120, "successes": 1, "failures": 0,
    }
    assert out["endpoint_history"][0]["endpoint"] == "markets"


def test_endpoint_observability_accepts_only_configured_time_windows() -> None:
    assert service._observability_hours(1) == 1
    assert service._observability_hours(120) == 120
    assert service._observability_hours(2) == 168


def test_contract_observability_shapes_decisions_and_recent_changes() -> None:
    conn = FakeConn([
        [("captured", 37), ("out_of_scope", 123)],
        [("ready", 12), ("blocked_discovery", 25)],
        [("polymarket.gamma:GET:/markets", "modified", "warning", "response changed", "t0", "open")],
    ])

    out = service.contract_observability(conn, "polymarket")

    assert out["capturable_operations"] == 37
    assert out["inventory_only_operations"] == 123
    assert out["execution_readiness"] == {"ready": 12, "blocked_discovery": 25}
    assert out["recent_changes"][0]["kind"] == "modified"


def test_list_detections_clamps_limit_and_shapes_rows() -> None:
    conn = FakeConn([
        [("polymarket_market", "0xabc", "BR", "prohibited", [{"name": "Lula"}], "t1")],
    ])
    out = service.list_detections(conn, limit=99999)
    assert out["limit"] == service.MAX_LIMIT       # clamped
    assert out["items"][0]["market_id"] == "0xabc"
    assert out["items"][0]["matched_entities"][0]["name"] == "Lula"


def test_list_detections_clamps_negative_offset_to_first_page() -> None:
    conn = FakeConn([[]])
    out = service.list_detections(conn, offset=-5)
    assert out["offset"] == 0


def test_list_evidence_clamps_limit_and_negative_offset() -> None:
    conn = FakeConn([[]])
    out = service.list_evidence(conn, limit=99999, offset=-1)
    assert out == {"items": [], "limit": service.MAX_LIMIT, "offset": 0, "count": 0}


def test_get_detection_returns_none_when_absent() -> None:
    conn = FakeConn([[]])  # empty history
    assert service.get_detection(conn, "kalshi_market", "NOPE") is None


def test_get_detection_bundles_history_and_packages() -> None:
    conn = FakeConn([
        [("kalshi_market", "KXP", "BR", "prohibited", [], 3, "t2")],  # history
        [(7, "BR", "prohibited", "deadbeef", "t3")],                  # packages
    ])
    out = service.get_detection(conn, "kalshi_market", "KXP")
    assert out["market_id"] == "KXP"
    assert len(out["detections"]) == 1
    assert out["evidence_packages"][0]["id"] == 7


def test_get_evidence_returns_stored_package_json() -> None:
    conn = FakeConn([[({"package_version": "1.0", "market": {"market_id": "KXP"}},)]])
    pkg = service.get_evidence(conn, 7)
    assert pkg["package_version"] == "1.0"


def test_get_evidence_none_when_missing() -> None:
    conn = FakeConn([[]])
    assert service.get_evidence(conn, 999) is None
