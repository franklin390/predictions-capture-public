from datetime import datetime, timezone

from capture.kalshi import catalog_capture


def test_top_level_catalog_contains_only_parameterless_or_configured_paths() -> None:
    assert "/markets/{ticker}" not in catalog_capture.SINGLETON_OPERATIONS
    assert "/historical/markets" in dict(catalog_capture.PAGINATED_OPERATIONS)
    assert dict(catalog_capture.PAGINATED_OPERATIONS)["/milestones"]["limit"] == 500
    assert "/markets/trades" in dict(catalog_capture.PAGINATED_OPERATIONS)
    assert "/series/fee_changes" in dict(catalog_capture.PAGINATED_OPERATIONS)
    assert catalog_capture._endpoint_key("/exchange/status") == "kalshi:GET:/exchange/status"


def test_resource_id_extraction_stays_on_the_catalogue_entity_boundary() -> None:
    payload = {"data": [{"ticker": "KXONE"}, {"nested": {"ticker": "KXTWO"}}]}

    assert catalog_capture._resource_ids(payload, ("ticker",)) == {"KXONE"}


def test_fanout_catalog_uses_parent_raw_responses() -> None:
    parent, fields = catalog_capture.FANOUT_OPERATIONS["/historical/markets/{ticker}"]

    assert parent == "/historical/markets"
    assert fields == ("ticker",)


def test_event_fanout_preserves_documented_series_relationships() -> None:
    events, markets = catalog_capture._event_series_pairs({
        "events": [{"event_ticker": "KXEVENT", "series_ticker": "KXSERIES", "markets": [{"ticker": "KXMARKET"}]}],
    })

    assert events == {("KXSERIES", "KXEVENT")}
    assert markets == {("KXSERIES", "KXMARKET")}


def test_series_detail_fanout_uses_the_public_series_catalogue() -> None:
    parent, fields = catalog_capture.FANOUT_OPERATIONS["/series/{series_ticker}"]

    assert parent == "/series"
    assert fields == ("ticker", "series_ticker")


def test_multi_identifier_live_and_candle_paths_use_specialized_relationships() -> None:
    assert {
        "/live_data/events/{event_ticker}",
        "/live_data/{type}/milestone/{milestone_id}",
        "/live_data/weather/{city}",
        "/series/{series_ticker}/events/{ticker}/candlesticks",
        "/series/{series_ticker}/markets/{ticker}/candlesticks",
    } == catalog_capture.SPECIAL_PATH_FANOUT_OPERATIONS
    assert catalog_capture.FANOUT_OPERATIONS["/multivariate_event_collections/{collection_ticker}"][1] == (
        "collection_ticker",
    )


def test_fanout_expansion_is_bounded_to_one_parent_response_per_worker_pass() -> None:
    assert catalog_capture.FANOUT_RESPONSE_LIMIT == 1


def test_public_candle_policy_is_bounded_and_versioned() -> None:
    parameters = catalog_capture._candle_parameters(datetime(2026, 8, 24, tzinfo=timezone.utc))

    assert catalog_capture.PUBLIC_INPUT_POLICY_VERSION == "public-v2"
    assert parameters == {"start_ts": 1786924800, "end_ts": 1787529600, "period_interval": 60}
    assert catalog_capture.MAX_MILESTONES_PER_LIVE_DATA_BATCH == 100


def test_live_data_fanout_uses_explicit_milestone_event_links_and_documented_weather_seed() -> None:
    payload = {"milestones": [{
        "id": "milestone-1",
        "related_event_tickers": ["KXEVENT"],
        "primary_event_tickers": ["KXPRIMARY"],
    }]}

    assert catalog_capture._milestone_event_tickers(payload) == {"KXEVENT", "KXPRIMARY"}
    assert catalog_capture.WEATHER_CITY_IDS == ("miami",)
    assert catalog_capture.WEATHER_LAST_SECONDS == 86_400


def test_legacy_catalog_entrypoint_delegates_to_bounded_worker(monkeypatch) -> None:
    seen = {}

    def fake_worker(conn, *, worker_id, max_tasks):
        seen.update(conn=conn, worker_id=worker_id, max_tasks=max_tasks)
        return 4

    monkeypatch.setattr(catalog_capture, "run_top_level_worker", fake_worker)
    assert catalog_capture.capture_top_level_public_operations(object()) == 4
    assert seen["worker_id"] == "run_capture"
    assert seen["max_tasks"] == 10
