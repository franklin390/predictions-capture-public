"""These tests mock the HTTP layer with respx, so they run without any real
network access — useful in a sandboxed environment, and useful in CI later.
The response shapes mirror Kalshi's actual OpenAPI schema for GET /markets
(fetched from docs.kalshi.com), trimmed to the fields that matter for these
tests.
"""
from __future__ import annotations

import httpx
import pytest
import respx
from base64 import b64decode, b64encode
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from capture.kalshi.client import KalshiAuthenticatedClient, KalshiClient

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


def _market(ticker: str) -> dict:
    return {
        "ticker": ticker,
        "event_ticker": "FED-26DEC",
        "market_type": "binary",
        "yes_sub_title": "Yes",
        "no_sub_title": "No",
        "status": "active",
        "yes_bid_dollars": "0.56",
        "yes_ask_dollars": "0.58",
        "volume_fp": "1204.00",
        "rules_primary": "Settles YES if...",
    }


@respx.mock
def test_iter_markets_follows_cursor_until_exhausted() -> None:
    page_1 = respx.get(f"{BASE_URL}/markets").mock(
        return_value=httpx.Response(
            200,
            json={"markets": [_market("A"), _market("B")], "cursor": "page2"},
        )
    )

    call_count = {"n": 0}

    def responder(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if "cursor" not in request.url.params:
            return httpx.Response(200, json={"markets": [_market("A")], "cursor": "page2"})
        return httpx.Response(200, json={"markets": [_market("C")], "cursor": ""})

    respx.get(f"{BASE_URL}/markets").mock(side_effect=responder)

    with KalshiClient() as client:
        tickers = [m["ticker"] for m in client.iter_markets()]

    assert tickers == ["A", "C"]
    assert call_count["n"] == 2


@respx.mock
def test_iter_markets_passes_status_filter() -> None:
    route = respx.get(f"{BASE_URL}/markets").mock(
        return_value=httpx.Response(200, json={"markets": [], "cursor": ""})
    )

    with KalshiClient() as client:
        list(client.iter_markets(status="open"))

    assert route.calls.last.request.url.params["status"] == "open"
    assert route.calls.last.request.url.params["limit"] == "1000"


@respx.mock
def test_get_retries_on_429_then_succeeds() -> None:
    responses = [
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, json={"markets": [_market("A")], "cursor": ""}),
    ]
    respx.get(f"{BASE_URL}/markets").mock(side_effect=responses)

    with KalshiClient() as client:
        tickers = [m["ticker"] for m in client.iter_markets()]

    assert tickers == ["A"]


@respx.mock
def test_observer_preserves_each_http_response_before_projection() -> None:
    observed = []
    respx.get(f"{BASE_URL}/markets").mock(
        return_value=httpx.Response(200, headers={"ETag": "v1"}, json={"markets": [], "cursor": ""})
    )

    with KalshiClient(response_observer=observed.append) as client:
        list(client.iter_markets())

    assert len(observed) == 1
    response = observed[0]
    assert response.endpoint_key == "kalshi:GET:/markets"
    assert response.request_parameters["limit"] == 1000
    assert response.http_status == 200
    assert response.json_body == {"markets": [], "cursor": ""}
    assert response.body == b'{"markets":[],"cursor":""}'


@respx.mock
def test_observer_keeps_the_perpetuals_registry_namespace() -> None:
    respx.get(f"{BASE_URL}/margin/exchange/status").mock(return_value=httpx.Response(200, json={"status": "open"}))
    observed = []

    with KalshiClient(response_observer=observed.append, endpoint_namespace="kalshi.perps") as client:
        assert client.get_public("/margin/exchange/status") == {"status": "open"}

    assert observed[0].endpoint_key == "kalshi.perps:GET:/margin/exchange/status"


@respx.mock
def test_get_raises_after_exhausting_retries_on_server_error() -> None:
    respx.get(f"{BASE_URL}/markets").mock(return_value=httpx.Response(500))

    with pytest.raises(httpx.HTTPStatusError):
        with KalshiClient() as client:
            list(client.iter_markets())


@respx.mock
def test_get_orderbook_hits_per_market_path_with_depth() -> None:
    route = respx.get(f"{BASE_URL}/markets/KXTEST/orderbook").mock(
        return_value=httpx.Response(
            200, json={"orderbook_fp": {"yes_dollars": [["0.55", "10"]], "no_dollars": []}}
        )
    )

    with KalshiClient() as client:
        book = client.get_orderbook("KXTEST", depth=5)

    assert book["orderbook_fp"]["yes_dollars"] == [["0.55", "10"]]
    assert route.calls.last.request.url.params["depth"] == "5"


@respx.mock
def test_iter_trades_paginates_and_scopes_by_ticker() -> None:
    def responder(request: httpx.Request) -> httpx.Response:
        if "cursor" not in request.url.params:
            return httpx.Response(
                200, json={"trades": [{"trade_id": "t1", "ticker": "KXTEST"}], "cursor": "p2"}
            )
        return httpx.Response(
            200, json={"trades": [{"trade_id": "t2", "ticker": "KXTEST"}], "cursor": ""}
        )

    route = respx.get(f"{BASE_URL}/markets/trades").mock(side_effect=responder)

    with KalshiClient() as client:
        trades = list(client.iter_trades(ticker="KXTEST", min_ts=1000))

    assert [t["trade_id"] for t in trades] == ["t1", "t2"]
    first_call = route.calls[0].request.url.params
    assert first_call["ticker"] == "KXTEST"
    assert first_call["min_ts"] == "1000"


@respx.mock
def test_get_candlesticks_requires_time_window_params() -> None:
    route = respx.get(
        f"{BASE_URL}/series/KXS/markets/KXTEST/candlesticks"
    ).mock(return_value=httpx.Response(200, json={"ticker": "KXTEST", "candlesticks": []}))

    with KalshiClient() as client:
        resp = client.get_candlesticks("KXS", "KXTEST", start_ts=100, end_ts=200, period_interval=60)

    assert resp["ticker"] == "KXTEST"
    params = route.calls.last.request.url.params
    assert params["start_ts"] == "100"
    assert params["end_ts"] == "200"
    assert params["period_interval"] == "60"


@respx.mock
def test_get_candlesticks_batch_joins_tickers() -> None:
    route = respx.get(f"{BASE_URL}/markets/candlesticks").mock(
        return_value=httpx.Response(200, json={"markets": []})
    )

    with KalshiClient() as client:
        client.get_candlesticks_batch(
            ["A", "B", "C"], start_ts=1, end_ts=2, period_interval=1440
        )

    assert route.calls.last.request.url.params["market_tickers"] == "A,B,C"


@respx.mock
def test_get_historical_candlesticks_uses_historical_market_path_and_window() -> None:
    route = respx.get(f"{BASE_URL}/historical/markets/KXOLD/candlesticks").mock(
        return_value=httpx.Response(200, json={"ticker": "KXOLD", "candlesticks": []})
    )

    with KalshiClient() as client:
        response = client.get_historical_candlesticks("KXOLD", start_ts=10, end_ts=20, period_interval=1440)

    assert response["ticker"] == "KXOLD"
    assert dict(route.calls.last.request.url.params) == {
        "start_ts": "10", "end_ts": "20", "period_interval": "1440",
    }


@respx.mock
def test_authenticated_get_uses_rsa_pss_headers_without_observing_secrets() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem_base64 = b64encode(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )).decode("ascii")
    route = respx.get(f"{BASE_URL}/portfolio/balance").mock(return_value=httpx.Response(200, json={"balance": 1}))
    observed = []

    with KalshiAuthenticatedClient(
        access_key_id="key-id", private_key_pem_base64=pem_base64, clock_ms=lambda: 1234,
        response_observer=observed.append,
    ) as client:
        assert client.get_restricted("/portfolio/balance") == {"balance": 1}

    request = route.calls.last.request
    assert request.headers["KALSHI-ACCESS-KEY"] == "key-id"
    assert request.headers["KALSHI-ACCESS-TIMESTAMP"] == "1234"
    private_key.public_key().verify(
        b64decode(request.headers["KALSHI-ACCESS-SIGNATURE"]), b"1234GET/portfolio/balance",
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256(),
    )
    assert observed[0].request_url == f"{BASE_URL}/portfolio/balance"
    assert "KALSHI-ACCESS" not in str(observed[0].headers)
