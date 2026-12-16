"""Orchestrates a full Kalshi capture run: walk every market and event,
write each one as a raw snapshot row. Designed to be called on a schedule
(cron, systemd timer, whatever) — see run_capture.py at the project root.
"""
from __future__ import annotations

import logging

from .. import db
from .catalog_capture import capture_top_level_public_operations
from .client import KalshiClient

logger = logging.getLogger(__name__)


def capture_markets(conn, capture_run_id: int | None = None) -> int:
    run_id = db.log_run_start(conn, source="kalshi", resource="markets", capture_run_id=capture_run_id)
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for market in client.iter_markets():
                db.insert_kalshi_market(conn, market, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi markets: captured %d rows", rows)
    except Exception as exc:  # noqa: BLE001 — log and re-raise, don't swallow
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi markets capture failed after %d rows", rows)
        raise
    return rows


def capture_events(conn, capture_run_id: int | None = None) -> int:
    run_id = db.log_run_start(conn, source="kalshi", resource="events", capture_run_id=capture_run_id)
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for event in client.iter_events():
                db.insert_kalshi_event(conn, event, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi events: captured %d rows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi events capture failed after %d rows", rows)
        raise
    return rows


def capture_series(conn, capture_run_id: int | None = None) -> int:
    run_id = db.log_run_start(conn, source="kalshi", resource="series", capture_run_id=capture_run_id)
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for series in client.iter_series():
                db.insert_kalshi_series(conn, series, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi series: captured %d rows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi series capture failed after %d rows", rows)
        raise
    return rows


def capture_orderbook(conn, tickers, depth: int | None = None) -> int:
    """Snapshot the resting orderbook for each ticker in `tickers`.

    Targeted, not a blanket sweep: the detection layer passes the specific
    markets it flagged (roadmap step 4), so this makes one call per flagged
    market, not one per market on the platform. See client.py on why orderbook
    is a public read despite the spec marking it auth-required.
    """
    run_id = db.log_run_start(conn, source="kalshi", resource="orderbook")
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for ticker in tickers:
                book = client.get_orderbook(ticker, depth=depth)
                db.insert_kalshi_orderbook(conn, ticker, book, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi orderbook: captured %d snapshots", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi orderbook capture failed after %d snapshots", rows)
        raise
    return rows


def capture_trades(conn, ticker: str, min_ts: int | None = None, max_ts: int | None = None) -> int:
    """Capture the public executed-trade tape for one market, optionally bounded
    to a [min_ts, max_ts] unix-second window. Paginates until exhausted.
    """
    run_id = db.log_run_start(conn, source="kalshi", resource="trades")
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for trade in client.iter_trades(ticker=ticker, min_ts=min_ts, max_ts=max_ts):
                db.insert_kalshi_trade(conn, trade, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi trades: captured %d trades for %s", rows, ticker)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi trades capture failed after %d trades", rows)
        raise
    return rows


def capture_candlesticks(
    conn, targets, start_ts: int, end_ts: int, period_interval: int
) -> int:
    """Capture historical candlesticks for each (series_ticker, ticker) pair in
    `targets` over the same [start_ts, end_ts] window at `period_interval`
    minutes. One stored row per market (the full response for its window).
    """
    run_id = db.log_run_start(conn, source="kalshi", resource="candlesticks")
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for series_ticker, ticker in targets:
                resp = client.get_candlesticks(
                    series_ticker, ticker, start_ts, end_ts, period_interval
                )
                db.insert_kalshi_candlesticks(
                    conn,
                    ticker,
                    resp,
                    series_ticker=series_ticker,
                    period_interval=period_interval,
                    start_ts=start_ts,
                    end_ts=end_ts,
                    run_id=run_id,
                )
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("kalshi candlesticks: captured %d market windows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("kalshi candlesticks capture failed after %d windows", rows)
        raise
    return rows


def capture_historical_candlesticks(
    conn, tickers, start_ts: int, end_ts: int, period_interval: int
) -> int:
    """Capture a bounded historical-candlestick window for each market ticker."""
    run_id = db.log_run_start(conn, source="kalshi", resource="historical_candlesticks")
    rows = 0
    try:
        with KalshiClient(response_observer=db.response_observer(conn, run_id)) as client:
            for ticker in tickers:
                response = client.get_historical_candlesticks(ticker, start_ts, end_ts, period_interval)
                db.insert_kalshi_candlesticks(
                    conn, ticker, response, period_interval=period_interval,
                    start_ts=start_ts, end_ts=end_ts, run_id=run_id,
                )
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        raise
    return rows


def run_full_capture(conn) -> None:
    # Recover interrupted jobs before recording a new run. Discovery remains
    # synchronous; catalog work is delegated to a bounded checkpointed batch.
    db.recover_stale_runs(conn)
    capture_run_id = db.log_capture_start(conn)
    try:
        capture_series(conn, capture_run_id)
        capture_events(conn, capture_run_id)  # now includes /events/multivariate — see client.py
        capture_markets(conn, capture_run_id)
        capture_top_level_public_operations(conn, capture_run_id)
    except Exception as exc:
        db.log_capture_finish(conn, capture_run_id, error=str(exc))
        raise
    db.log_capture_finish(conn, capture_run_id)
