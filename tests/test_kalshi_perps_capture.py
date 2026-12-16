from datetime import datetime, timezone

from capture.kalshi import perps_capture


def test_perpetuals_fanout_uses_only_preserved_market_tickers() -> None:
    parent, fields = perps_capture.FANOUT_OPERATIONS["/margin/markets/{ticker}/orderbook"]

    assert parent == "/margin/markets"
    assert fields == ("ticker",)
    assert perps_capture._values({"markets": [{"ticker": "BTC-PERP"}]}, fields) == {"BTC-PERP"}
    assert perps_capture._values({"markets": [{"ticker": "BTC-PERP", "nested": {"ticker": "WRONG"}}]}, fields) == {"BTC-PERP"}


def test_perpetuals_namespace_is_distinct_from_event_contracts() -> None:
    assert perps_capture._key("/margin/markets") == "kalshi.perps:GET:/margin/markets"


def test_perpetuals_public_policy_covers_ticker_derived_candles_and_trades() -> None:
    assert "/margin/markets/{ticker}/candlesticks" in perps_capture.FANOUT_OPERATIONS
    assert perps_capture.FANOUT_QUERY_OPERATIONS == ("/margin/funding_rates/estimate", "/margin/trades")
    assert perps_capture._candle_parameters(datetime(2026, 8, 24, tzinfo=timezone.utc))["period_interval"] == 60


def test_legacy_perps_repair_targets_only_parameterized_public_routes() -> None:
    assert {perps_capture._key(path) for path in (*perps_capture.FANOUT_OPERATIONS, *perps_capture.FANOUT_QUERY_OPERATIONS)} == {
        "kalshi.perps:GET:/margin/funding_rates/estimate",
        "kalshi.perps:GET:/margin/markets/{ticker}",
        "kalshi.perps:GET:/margin/markets/{ticker}/candlesticks",
        "kalshi.perps:GET:/margin/markets/{ticker}/orderbook",
        "kalshi.perps:GET:/margin/trades",
    }
