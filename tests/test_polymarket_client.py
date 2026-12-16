from __future__ import annotations

import httpx
import respx

import pytest

from capture.polymarket.client import PolymarketClient, PolymarketClobClient

BASE_URL = "https://gamma-api.polymarket.com"
CLOB_URL = "https://clob.polymarket.com"


def _market(condition_id: str) -> dict:
    return {
        "conditionId": condition_id,
        "question": "Will it happen?",
        "active": True,
        "closed": False,
        "volume": "10432.55",
        "outcomes": '["Yes", "No"]',
    }


@respx.mock
def test_iter_markets_paginates_until_empty_page() -> None:
    # Gamma caps pages at 100 rows regardless of the requested limit, so the
    # client must advance offset by the ROWS RETURNED and stop only on an empty
    # page — never assume "short page == last page" (that bug capped capture at
    # the first 100 markets). Two full 100-row pages, then an empty one.
    page_a = [_market(f"a{i}") for i in range(100)]
    page_b = [_market(f"b{i}") for i in range(100)]

    call_offsets: list[int] = []

    def responder(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        call_offsets.append(offset)
        if offset == 0:
            return httpx.Response(200, json=page_a)
        if offset == 100:
            return httpx.Response(200, json=page_b)
        return httpx.Response(200, json=[])  # empty -> stop

    respx.get(f"{BASE_URL}/markets").mock(side_effect=responder)

    with PolymarketClient(min_interval_seconds=0) as client:
        markets = list(client.iter_markets())

    assert len(markets) == 200
    assert markets[-1]["conditionId"] == "b99"
    # advanced by rows returned (100), not by the requested limit, and made the
    # extra call that saw the empty page
    assert call_offsets == [0, 100, 200]


@respx.mock
def test_iter_markets_stops_when_first_page_shorter_than_limit() -> None:
    # A first page of 100 while the client requested more must NOT end iteration
    # (the old bug). Only an empty page ends it.
    page = [_market(f"m{i}") for i in range(100)]
    calls = {"n": 0}

    def responder(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=page if calls["n"] == 1 else [])

    respx.get(f"{BASE_URL}/markets").mock(side_effect=responder)

    with PolymarketClient(min_interval_seconds=0) as client:
        markets = list(client.iter_markets())

    assert len(markets) == 100
    assert calls["n"] == 2  # fetched page, then the empty page that stopped it


@respx.mock
def test_iter_markets_active_only_sets_filters() -> None:
    route = respx.get(f"{BASE_URL}/markets").mock(
        return_value=httpx.Response(200, json=[])
    )

    with PolymarketClient(min_interval_seconds=0) as client:
        list(client.iter_markets(active_only=True))

    params = route.calls.last.request.url.params
    assert params["active"] == "true"
    assert params["closed"] == "false"


@respx.mock
def test_iter_events_handles_dict_envelope_shape() -> None:
    # Defensive path: if Gamma ever wraps the list in {"data": [...]}
    # instead of returning a bare list, the client should still work. First
    # call returns the wrapped page, second returns an empty one to stop.
    calls = {"n": 0}

    def responder(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"data": [{"id": "evt-1"}]})
        return httpx.Response(200, json={"data": []})

    respx.get(f"{BASE_URL}/events").mock(side_effect=responder)

    with PolymarketClient(min_interval_seconds=0) as client:
        events = list(client.iter_events())

    assert events == [{"id": "evt-1"}]


@respx.mock
def test_iter_public_pages_preserves_offset_progress_for_any_gamma_catalog() -> None:
    offsets: list[int] = []

    def responder(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        return httpx.Response(200, json=[{"id": "tag-1"}] if offset == 0 else [])

    respx.get(f"{BASE_URL}/tags").mock(side_effect=responder)
    with PolymarketClient(min_interval_seconds=0) as client:
        pages = list(client.iter_public_pages("/tags", page_size=100))

    assert pages == [[{"id": "tag-1"}], []]
    assert offsets == [0, 1]


@respx.mock
def test_iter_public_pages_stops_before_a_provider_offset_bound() -> None:
    offsets: list[int] = []

    def responder(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        return httpx.Response(200, json=[{"id": str(offset)}] * 100)

    respx.get(f"{BASE_URL}/markets").mock(side_effect=responder)
    with PolymarketClient(min_interval_seconds=0) as client:
        pages = list(client.iter_public_pages("/markets", page_size=100, max_offset=200))

    assert [page[0] for page in pages] == [{"id": "0"}, {"id": "100"}, {"id": "200"}]
    assert offsets == [0, 100, 200]


@respx.mock
def test_clob_get_book_passes_token_id() -> None:
    route = respx.get(f"{CLOB_URL}/book").mock(
        return_value=httpx.Response(
            200, json={"asset_id": "tok1", "bids": [{"price": "0.55", "size": "10"}], "asks": []}
        )
    )

    with PolymarketClobClient(min_interval_seconds=0) as client:
        book = client.get_book("tok1")

    assert book["asset_id"] == "tok1"
    assert route.calls.last.request.url.params["token_id"] == "tok1"


@respx.mock
def test_clob_generic_public_read_preserves_query_parameters() -> None:
    route = respx.get(f"{CLOB_URL}/midpoint").mock(return_value=httpx.Response(200, json={"mid": "0.5"}))

    with PolymarketClobClient(min_interval_seconds=0) as client:
        assert client.get_public("/midpoint", {"token_id": "tok1"}) == {"mid": "0.5"}

    assert route.calls.last.request.url.params["token_id"] == "tok1"


@respx.mock
def test_clob_prices_history_with_interval() -> None:
    route = respx.get(f"{CLOB_URL}/prices-history").mock(
        return_value=httpx.Response(200, json={"history": [{"t": 1787414417, "p": 0.1}]})
    )

    with PolymarketClobClient(min_interval_seconds=0) as client:
        resp = client.get_prices_history("tok1", interval="1d", fidelity=60)

    assert resp["history"][0]["p"] == 0.1
    params = route.calls.last.request.url.params
    assert params["market"] == "tok1"   # token id goes in `market`, per Polymarket
    assert params["interval"] == "1d"
    assert params["fidelity"] == "60"


@respx.mock
def test_clob_prices_history_with_explicit_window() -> None:
    route = respx.get(f"{CLOB_URL}/prices-history").mock(
        return_value=httpx.Response(200, json={"history": []})
    )

    with PolymarketClobClient(min_interval_seconds=0) as client:
        client.get_prices_history("tok1", start_ts=100, end_ts=200, fidelity=1)

    params = route.calls.last.request.url.params
    assert params["startTs"] == "100"
    assert params["endTs"] == "200"


def test_clob_prices_history_requires_a_window() -> None:
    with PolymarketClobClient(min_interval_seconds=0) as client:
        with pytest.raises(ValueError):
            client.get_prices_history("tok1")
