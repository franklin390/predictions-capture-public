from __future__ import annotations

import logging

from .. import db
from .client import PolymarketClient, PolymarketClobClient

logger = logging.getLogger(__name__)


def capture_markets(conn, capture_run_id: int | None = None) -> int:
    run_id = db.log_run_start(conn, source="polymarket", resource="markets", capture_run_id=capture_run_id)
    rows = 0
    try:
        with PolymarketClient(response_observer=db.response_observer(conn, run_id)) as client:
            for market in client.iter_markets():
                db.insert_polymarket_market(conn, market, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("polymarket markets: captured %d rows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("polymarket markets capture failed after %d rows", rows)
        raise
    return rows


def capture_events(conn, capture_run_id: int | None = None) -> int:
    run_id = db.log_run_start(conn, source="polymarket", resource="events", capture_run_id=capture_run_id)
    rows = 0
    try:
        with PolymarketClient(response_observer=db.response_observer(conn, run_id)) as client:
            for event in client.iter_events():
                db.insert_polymarket_event(conn, event, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("polymarket events: captured %d rows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("polymarket events capture failed after %d rows", rows)
        raise
    return rows


def capture_clob_book(conn, token_ids) -> int:
    """Snapshot the CLOB order book for each outcome token in `token_ids`.

    Targeted, not a blanket sweep: the detection layer passes the token ids of
    markets it flagged (parsed from a Gamma market's `clobTokenIds`). One call
    per token, keyed by token id in storage.
    """
    run_id = db.log_run_start(conn, source="polymarket", resource="clob_book")
    rows = 0
    try:
        with PolymarketClobClient(response_observer=db.response_observer(conn, run_id)) as client:
            for token_id in token_ids:
                book = client.get_book(token_id)
                db.insert_polymarket_clob_book(conn, token_id, book, run_id=run_id)
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("polymarket clob book: captured %d snapshots", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("polymarket clob book capture failed after %d snapshots", rows)
        raise
    return rows


def capture_price_history(
    conn,
    token_ids,
    *,
    interval: str | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
    fidelity: int | None = None,
) -> int:
    """Capture the CLOB price-history timeseries for each token, over the same
    window (either `interval` or start_ts/end_ts) at `fidelity` minutes. One
    stored row per token (the full response for its window).
    """
    run_id = db.log_run_start(conn, source="polymarket", resource="price_history")
    rows = 0
    try:
        with PolymarketClobClient(response_observer=db.response_observer(conn, run_id)) as client:
            for token_id in token_ids:
                resp = client.get_prices_history(
                    token_id,
                    interval=interval,
                    start_ts=start_ts,
                    end_ts=end_ts,
                    fidelity=fidelity,
                )
                db.insert_polymarket_price_history(
                    conn,
                    token_id,
                    resp,
                    fidelity=fidelity,
                    start_ts=start_ts,
                    end_ts=end_ts,
                    run_id=run_id,
                )
                rows += 1
        db.log_run_finish(conn, run_id, rows_written=rows)
        logger.info("polymarket price history: captured %d token windows", rows)
    except Exception as exc:  # noqa: BLE001
        db.log_run_finish(conn, run_id, rows_written=rows, error=str(exc))
        logger.exception("polymarket price history capture failed after %d windows", rows)
        raise
    return rows


def run_full_capture(conn) -> None:
    # Blanket sweep stays Gamma discovery-only. CLOB book + price history are
    # targeted reads driven by the detection layer for flagged markets.
    capture_run_id = db.log_capture_start(conn)
    try:
        capture_events(conn, capture_run_id)
        capture_markets(conn, capture_run_id)
    except Exception as exc:
        db.log_capture_finish(conn, capture_run_id, error=str(exc))
        raise
    db.log_capture_finish(conn, capture_run_id)
