"""Unit tests for the new evidence-timeline insert functions.

There's no Postgres in this environment (psycopg/PG aren't installed — same wall
the README documents for the live pipeline run), so these use a fake cursor to
verify each insert targets the right table/columns, serializes raw_json, and
threads the key values through in order. That's the part most likely to drift
out of sync with schema.sql; the actual JSONB round-trip was exercised against
real Postgres by the pipeline run described in the README.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from capture import db
from capture.http_observation import HttpObservation


class FakeCursor:
    def __init__(self, sink: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._sink = sink

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self._sink.append((sql, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class FakeConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.calls)


def test_insert_kalshi_orderbook_serializes_book() -> None:
    conn = FakeConn()
    book = {"orderbook_fp": {"yes_dollars": [["0.55", "10"]], "no_dollars": []}}
    db.insert_kalshi_orderbook(conn, "KXTEST", book)  # type: ignore[arg-type]

    sql, params = conn.calls[0]
    assert "raw.order_books" in sql
    assert params[0] == "KXTEST"
    assert json.loads(params[3]) == book


def test_insert_kalshi_trade_keys_on_trade_id_and_ticker() -> None:
    conn = FakeConn()
    trade = {"trade_id": "t-1", "ticker": "KXTEST", "yes_price_dollars": "0.94"}
    db.insert_kalshi_trade(conn, trade)  # type: ignore[arg-type]

    sql, params = conn.calls[0]
    assert "raw.trades" in sql
    assert params[0] == "t-1"
    assert params[1] == "KXTEST"
    assert json.loads(params[4]) == trade


def test_insert_kalshi_candlesticks_threads_window_metadata() -> None:
    conn = FakeConn()
    resp = {"ticker": "KXTEST", "candlesticks": []}
    db.insert_kalshi_candlesticks(
        conn,  # type: ignore[arg-type]
        "KXTEST",
        resp,
        series_ticker="KXS",
        period_interval=60,
        start_ts=100,
        end_ts=200,
    )

    sql, params = conn.calls[0]
    assert "raw.candlesticks" in sql
    assert params[:5] == ("KXTEST", "KXS", 60, 100, 200)
    assert json.loads(params[7]) == resp


def test_insert_polymarket_clob_book_serializes_book() -> None:
    conn = FakeConn()
    book = {"asset_id": "tok1", "bids": [], "asks": []}
    db.insert_polymarket_clob_book(conn, "tok1", book)  # type: ignore[arg-type]

    sql, params = conn.calls[0]
    assert "raw.clob_books" in sql
    assert params[0] == "tok1"
    assert json.loads(params[3]) == book


def test_insert_polymarket_price_history_threads_window_metadata() -> None:
    conn = FakeConn()
    resp = {"history": [{"t": 1787414417, "p": 0.1}]}
    db.insert_polymarket_price_history(
        conn,  # type: ignore[arg-type]
        "tok1",
        resp,
        fidelity=60,
        start_ts=100,
        end_ts=200,
    )

    sql, params = conn.calls[0]
    assert "raw.price_history" in sql
    assert params[:4] == ("tok1", 60, 100, 200)
    assert json.loads(params[6]) == resp


def test_insert_market_detection_serializes_matched_entities() -> None:
    conn = FakeConn()
    matched = [{"name": "Lula", "category": "prohibited", "theme": "politics"}]
    db.insert_market_detection(
        conn,  # type: ignore[arg-type]
        source="kalshi_market",
        market_id="KXPRES-BR",
        jurisdiction="BR",
        classification="prohibited",
        matched_entities=matched,
        raw_ref=42,
    )

    sql, params = conn.calls[0]
    assert "compliance.detections" in sql
    assert params[0] == "kalshi_market"
    assert params[1] == "KXPRES-BR"
    assert params[2] == "BR"
    assert params[3] == "prohibited"
    assert json.loads(params[4]) == matched
    assert params[5] == 42


def test_insert_endpoint_response_preserves_bytes_and_contract_fingerprint() -> None:
    conn = FakeConn()
    payload = {"markets": [{"ticker": "KXTEST", "yes_bid": 55}]}
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    db.insert_endpoint_response(
        conn,  # type: ignore[arg-type]
        endpoint_key="kalshi.markets",
        request_url="https://example.test/markets?limit=1",
        request_parameters={"limit": 1},
        http_status=200,
        payload_bytes=body,
        payload_json=payload,
        response_headers={"etag": "abc"},
        run_id=9,
        contract_version="openapi:abc",
    )

    sql, params = conn.calls[0]
    assert "raw.endpoint_responses" in sql
    assert params[0] == 9
    assert params[1] == "kalshi.markets"
    assert params[8] == body
    assert json.loads(params[9]) == payload
    assert len(params[10]) == 64  # body SHA-256
    assert len(params[11]) == 64  # structural contract fingerprint
    assert params[12] == "openapi:abc"
    assert params[13:] == (False, None)


def test_insert_restricted_endpoint_response_uses_isolated_schema() -> None:
    conn = FakeConn()
    db.insert_endpoint_response(
        conn,  # type: ignore[arg-type]
        endpoint_key="kalshi:GET:/portfolio/balance", request_url="https://example.test/portfolio/balance",
        request_parameters={}, http_status=200, payload_bytes=b'{"balance":1}', payload_json={"balance": 1},
        storage_schema="restricted_raw",
    )

    assert "restricted_raw.endpoint_responses" in conn.calls[0][0]


def test_response_observer_uses_the_registry_template_for_a_concrete_request() -> None:
    conn = FakeConn()
    observer = db.response_observer(
        conn, 12, endpoint_key_override="polymarket.gamma:GET:/markets/{id}",
    )

    observer(HttpObservation(
        endpoint_key="polymarket.gamma:GET:/markets/123", request_url="https://example.test/markets/123",
        request_parameters={}, http_status=200, content_type="application/json", headers={},
        body=b'{"id":"123"}', json_body={"id": "123"},
    ))

    assert conn.calls[0][1][1] == "polymarket.gamma:GET:/markets/{id}"


def test_recover_stale_runs_closes_orphaned_endpoint_and_parent_runs() -> None:
    conn = FakeConn()

    db.recover_stale_runs(conn)  # type: ignore[arg-type]

    assert len(conn.calls) == 2
    assert "UPDATE operations.endpoint_runs" in conn.calls[0][0]
    assert "status = 'stale'" in conn.calls[0][0]
    assert "UPDATE operations.capture_runs" in conn.calls[1][0]
    assert "NOT EXISTS" in conn.calls[1][0]


def test_enqueue_capture_task_is_deduplicated_and_never_replaces_a_lease() -> None:
    conn = FakeConn()

    db.enqueue_capture_task(  # type: ignore[arg-type]
        conn, endpoint_key="kalshi:GET:/markets/{ticker}", resource_key="KXTEST", request_parameters={"status": "open"}
    )

    sql, params = conn.calls[0]
    assert "operations.capture_tasks" in sql
    assert "ON CONFLICT" in sql
    assert "status <> 'leased'" in sql
    assert "status = 'pending'" in sql
    assert params[0:2] == ("kalshi:GET:/markets/{ticker}", "KXTEST")
    assert len(params[3]) == 64


def test_finish_capture_task_can_release_a_cursor_checkpoint_for_the_next_batch() -> None:
    conn = FakeConn()

    db.finish_capture_task(  # type: ignore[arg-type]
        conn, task_id=7, worker_id="worker", success=True, next_attempt_at=datetime.now(timezone.utc),
        checkpoint={"cursor": "next"}, terminal=False,
    )

    sql, params = conn.calls[0]
    assert "checkpoint = %s" in sql
    assert params[0] == "pending"
    assert json.loads(params[4]) == {"cursor": "next"}


def test_endpoint_circuit_breaker_keeps_one_probe_and_disables_its_siblings() -> None:
    conn = FakeConn()

    db.disable_other_endpoint_tasks(  # type: ignore[arg-type]
        conn, endpoint_key="polymarket.clob:GET:/midpoints", keep_task_id=17,
        reason="Upstream contract probe rejected the documented query.",
    )

    sql, params = conn.calls[0]
    assert "status = 'disabled'" in sql
    assert "_id <> %s" in sql
    assert params == (
        "Upstream contract probe rejected the documented query.",
        "polymarket.clob:GET:/midpoints", 17,
    )


def test_claim_capture_task_restricts_leases_to_the_requested_registry_scope() -> None:
    conn = FakeConn()

    db.claim_capture_task(conn, worker_id="restricted-worker", execution_scope="restricted")  # type: ignore[arg-type]

    sql, params = conn.calls[-1]
    assert "registry.execution_scope" in sql
    assert "endpoint_key LIKE" in sql
    assert "%s::text IS NULL" in sql
    assert "registry.execution_scope = %s::text" in sql
    assert params[3:5] == ("restricted", "restricted")


def test_coverage_prioritization_selects_one_pending_task_per_unobserved_endpoint() -> None:
    conn = FakeConn()

    db.prioritize_unobserved_endpoint_tasks(conn, endpoint_prefix="polymarket.")  # type: ignore[arg-type]

    sql, params = conn.calls[0]
    assert "DISTINCT ON (task.endpoint_key)" in sql
    assert "raw.endpoint_responses" in sql
    assert "response.http_status BETWEEN 200 AND 299" in sql
    assert "task.status IN ('pending', 'succeeded')" in sql
    assert params[0] == "polymarket."
    assert params[1] == 5


def test_strategy_refresh_is_safe_when_registry_is_empty() -> None:
    conn = FakeConn()

    assert db.refresh_endpoint_execution_strategies(conn) == 0  # type: ignore[arg-type]
    assert "FROM operations.endpoint_registry" in conn.calls[0][0]
