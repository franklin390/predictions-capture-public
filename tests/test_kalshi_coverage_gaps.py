from __future__ import annotations

import httpx
import respx

from capture.kalshi.client import KalshiClient

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


@respx.mock
def test_iter_events_pulls_both_regular_and_multivariate() -> None:
    respx.get(f"{BASE_URL}/events").mock(
        return_value=httpx.Response(
            200, json={"events": [{"event_ticker": "REG-1"}], "cursor": ""}
        )
    )
    respx.get(f"{BASE_URL}/events/multivariate").mock(
        return_value=httpx.Response(
            200, json={"events": [{"event_ticker": "MVE-1"}], "cursor": ""}
        )
    )

    with KalshiClient() as client:
        events = list(client.iter_events())

    by_ticker = {e["event_ticker"]: e for e in events}
    assert by_ticker["REG-1"]["_mve"] is False
    assert by_ticker["MVE-1"]["_mve"] is True


@respx.mock
def test_iter_events_can_skip_multivariate() -> None:
    route = respx.get(f"{BASE_URL}/events/multivariate")
    respx.get(f"{BASE_URL}/events").mock(
        return_value=httpx.Response(200, json={"events": [], "cursor": ""})
    )

    with KalshiClient() as client:
        list(client.iter_events(include_multivariate=False))

    assert route.call_count == 0


@respx.mock
def test_iter_series_filters_by_category() -> None:
    route = respx.get(f"{BASE_URL}/series").mock(
        return_value=httpx.Response(
            200,
            json={"series": [{"ticker": "FED", "category": "Economics"}], "cursor": ""},
        )
    )

    with KalshiClient() as client:
        series = list(client.iter_series(category="Economics"))

    assert series == [{"ticker": "FED", "category": "Economics"}]
    assert route.calls.last.request.url.params["category"] == "Economics"


@respx.mock
def test_get_categories_hits_search_tags_endpoint() -> None:
    respx.get(f"{BASE_URL}/search/tags_by_categories").mock(
        return_value=httpx.Response(200, json={"categories": ["Politics", "Economics"]})
    )

    with KalshiClient() as client:
        result = client.get_categories()

    assert result == {"categories": ["Politics", "Economics"]}
