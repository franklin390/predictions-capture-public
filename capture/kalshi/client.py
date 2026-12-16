"""Raw client for Kalshi's documented REST GET surface.

Kalshi actually publishes FOUR specs (docs.kalshi.com/welcome): openapi.yaml
and asyncapi.yaml for event-contract markets (what this module covers), plus
perps_openapi.yaml / perps_asyncapi.yaml for a *separate* leveraged
perpetual-futures product that isn't a prediction market in the sense this
project cares about — deliberately out of scope, not an oversight.

Within event-contract REST, confirmed against the live OpenAPI schema:
  - Base URL: https://external-api.kalshi.com/trade-api/v2
  - GET /markets, /events, /events/multivariate, /series and
    /search/tags_by_categories all have `security: []` — no API key needed.
  - Pagination is cursor-based: pass `cursor` from the previous response;
    an empty/missing cursor means you've reached the last page.
  - `limit` maxes out at 1000 for /markets, lower for other endpoints.
  - GET /events excludes multivariate ("combo") events by design — those
    only show up via GET /events/multivariate. Easy to miss silently, so
    iter_events() below pulls both and tags which stream each came from.
  - Category/tag discovery is a separate walk: /search/tags_by_categories
    lists what categories exist, /series?category=... lists series in one,
    /markets?series_ticker=... lists markets in a series. This gives a
    structured category signal straight from Kalshi — worth preferring over
    inferring category from title text alone for the detection layer.

Orderbook, public trade history, and candlesticks ARE wired up now (methods
below), confirmed against the live spec AND a live unauthenticated call on
2026-08-23 — these feed the evidence-package price/volume timeline:
  - GET /markets/{ticker}/orderbook -> {"orderbook_fp": {"yes_dollars": [...],
    "no_dollars": [...]}}. Single snapshot, no pagination. Also a batch form,
    GET /markets/orderbooks?tickers=... -> {"orderbooks": [...]}.
  - GET /markets/trades -> {"trades": [...], "cursor": ...}, cursor-paginated
    like /markets; each trade carries trade_id, ticker, created_time, prices.
    This is the PUBLIC tape of executed trades, not per-user fills (which live
    under /portfolio and are out of scope) — safe for a read-only monitor.
  - Candlesticks: per-market GET /series/{series_ticker}/markets/{ticker}/
    candlesticks and batch GET /markets/candlesticks?market_tickers=...; both
    REQUIRE start_ts, end_ts, period_interval (minutes) — no defaults.

  ⚠ SPEC-vs-REALITY divergence (verified 2026-08-23): the live openapi.yaml
  marks BOTH orderbook endpoints as auth-required (kalshiAccessKey/Signature/
  Timestamp), yet the live API served them 200 with no credentials. This
  project's premise is "no API key, no account" (see docs/project-context.md), so they're
  wired as public reads — but Kalshi's own spec says it may start enforcing
  auth, in which case these will 401. capture.py logs that into capture_runs
  rather than crashing; if it starts happening, that's the signal to decide
  whether orderbook depth is worth taking on Kalshi auth for. Candlesticks and
  trades are spec-confirmed public, so they're the safer evidence signal.

The base client issues only unsigned public GETs. KalshiAuthenticatedClient
adds RSA-PSS headers for explicitly enabled restricted GETs; it contains no
mutating request method and never exposes credentials to observers.
"""
from __future__ import annotations

import json
import base64
import time
from typing import Any, Callable, Iterator

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ..config import settings
from ..http_observation import HttpObservation


class KalshiClient:
    def __init__(
        self, base_url: str | None = None, response_observer: Callable[[HttpObservation], None] | None = None,
        endpoint_namespace: str = "kalshi",
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url or settings.kalshi_base_url,
            timeout=settings.request_timeout_seconds,
            headers={"User-Agent": "prediction-capture/0.1"},
        )
        self._response_observer = response_observer
        self._endpoint_namespace = endpoint_namespace

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "KalshiClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _observe(self, path: str, params: dict[str, Any] | None, resp: httpx.Response) -> Any | None:
        try:
            parsed = resp.json()
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if self._response_observer is not None:
            allowed = {key: value for key, value in resp.headers.items() if key.lower() in {"content-type", "etag", "last-modified", "cache-control", "retry-after"}}
            self._response_observer(HttpObservation(
                endpoint_key=f"{self._endpoint_namespace}:GET:{path}", request_url=str(resp.request.url), request_parameters=params or {},
                http_status=resp.status_code, content_type=resp.headers.get("content-type"), headers=allowed,
                body=resp.content, json_body=parsed,
            ))
        return parsed

    def _request_headers(self, path: str) -> dict[str, str] | None:
        """Return ephemeral request headers; subclasses may sign a read."""
        return None

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(settings.max_retries):
            try:
                resp = self._client.get(path, params=params, headers=self._request_headers(path))
            except httpx.TransportError as exc:
                last_exc = exc
                time.sleep(2**attempt)
                continue

            parsed = self._observe(path, params, resp)
            if resp.status_code == 429:
                wait = float(resp.headers.get("Retry-After", 2**attempt))
                time.sleep(wait)
                continue

            resp.raise_for_status()
            if not isinstance(parsed, dict):
                raise ValueError(f"{path} returned non-object JSON")
            return parsed

        assert last_exc is not None
        raise last_exc

    def iter_markets(self, status: str | None = None) -> Iterator[dict[str, Any]]:
        """Yield every market, paginating until Kalshi stops returning a cursor.

        status: one of unopened/open/paused/closed/settled, or None for all.
        Settled markets older than Kalshi's historical cutoff won't appear
        here — see GET /historical/markets in the docs for backfilling those.
        """
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {"limit": settings.kalshi_page_size}
            if status:
                params["status"] = status
            if cursor:
                params["cursor"] = cursor

            page = self._get("/markets", params=params)
            yield from page["markets"]

            cursor = page.get("cursor") or None
            if not cursor:
                break

    def iter_events(self, include_multivariate: bool = True) -> Iterator[dict[str, Any]]:
        """Yield every event, same cursor contract as /markets.

        GET /events excludes multivariate ("combo") events by design — this
        was the silent gap in the first version of this client. When
        include_multivariate=True (default), also walks
        GET /events/multivariate and tags each yielded event with
        "_mve": True/False so downstream code (and the raw_json audit trail)
        can tell which stream it came from.
        """
        for event in self._iter_paginated("/events", extra_params=None):
            event["_mve"] = False
            yield event

        if include_multivariate:
            for event in self._iter_paginated("/events/multivariate", extra_params=None):
                event["_mve"] = True
                yield event

    def _iter_paginated(
        self, path: str, extra_params: dict[str, Any] | None, limit: int = 200
    ) -> Iterator[dict[str, Any]]:
        cursor: str | None = None
        # Response envelope key varies by resource ("events", "series", ...).
        # Every list response on this API is {<plural-of-resource>: [...],
        # "cursor": ...}; take whichever list-valued key isn't "cursor".
        while True:
            params: dict[str, Any] = {"limit": limit, **(extra_params or {})}
            if cursor:
                params["cursor"] = cursor

            page = self._get(path, params=params)
            items_key = next(k for k, v in page.items() if k != "cursor" and isinstance(v, list))
            yield from page[items_key]

            cursor = page.get("cursor") or None
            if not cursor:
                break

    def iter_series(self, category: str | None = None) -> Iterator[dict[str, Any]]:
        """List series, optionally filtered by category. Series are the
        grouping level above markets/events and carry Kalshi's own
        `category` and `tags` fields — a structured classification signal,
        rather than inferring category from free-text titles.
        """
        params = {"category": category} if category else None
        yield from self._iter_paginated("/series", extra_params=params)

    def get_categories(self) -> dict[str, Any]:
        """GET /search/tags_by_categories — the category/tag taxonomy Kalshi
        itself uses. Call this first to discover what categories exist
        (e.g. "Politics", "Economics", "Sports") before filtering
        iter_series(category=...) by one of them.
        """
        return self._get("/search/tags_by_categories")

    def get_public(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute one already-classified public read operation.

        The caller must obtain the path from the versioned registry, never from
        external input. `_get` preserves the full HTTP response via the
        configured observer before returning this parsed convenience value.
        """
        return self._get(path, params=params)

    def iter_public_pages(
        self, path: str, params: dict[str, Any] | None = None, limit: int = 200
    ) -> Iterator[dict[str, Any]]:
        """Cursor-walk an arbitrary Kalshi public list endpoint, yielding pages.

        Returning pages rather than records is deliberate: the universal raw
        envelope represents upstream responses exactly, including empty final
        pages and changed envelope shapes.
        """
        cursor: str | None = None
        while True:
            query = {"limit": limit, **(params or {})}
            if cursor:
                query["cursor"] = cursor
            page = self._get(path, params=query)
            yield page
            cursor = page.get("cursor") or None
            if not cursor:
                break

    # --- Evidence-timeline reads (targeted by ticker, not full-catalog walks) ---
    # These aren't part of run_full_capture's blanket sweep: they're fetched for
    # a specific market once the detection layer has flagged it as relevant, to
    # build that market's price/volume timeline (roadmap step 4). Blanket-pulling
    # an orderbook for every one of thousands of markets each run would be a lot
    # of calls for data nobody looks at until a market is flagged.

    def get_orderbook(self, ticker: str, depth: int | None = None) -> dict[str, Any]:
        """GET /markets/{ticker}/orderbook — a single point-in-time snapshot of
        the resting bids/asks. `depth` optionally caps price levels per side.

        See the class docstring: the spec marks this auth-required but the live
        API serves it publicly; wired as a public read, will 401 if that changes.
        """
        params = {"depth": depth} if depth is not None else None
        return self._get(f"/markets/{ticker}/orderbook", params=params)

    def get_orderbooks(self, tickers: list[str]) -> dict[str, Any]:
        """GET /markets/orderbooks — batch form of get_orderbook for several
        tickers in one call. Same public-vs-spec-auth caveat as get_orderbook.
        """
        return self._get("/markets/orderbooks", params={"tickers": tickers})

    def iter_trades(
        self,
        ticker: str | None = None,
        min_ts: int | None = None,
        max_ts: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """GET /markets/trades — the public tape of executed trades, cursor-
        paginated like /markets. `ticker` scopes to one market; `min_ts`/`max_ts`
        (unix seconds) bound the window. Each trade has trade_id, ticker,
        created_time, and yes/no prices. This is public market data, NOT
        per-user fills (those are /portfolio/fills, out of scope).
        """
        extra: dict[str, Any] = {}
        if ticker is not None:
            extra["ticker"] = ticker
        if min_ts is not None:
            extra["min_ts"] = min_ts
        if max_ts is not None:
            extra["max_ts"] = max_ts
        yield from self._iter_paginated("/markets/trades", extra_params=extra, limit=1000)

    def get_candlesticks(
        self,
        series_ticker: str,
        ticker: str,
        start_ts: int,
        end_ts: int,
        period_interval: int,
        include_latest_before_start: bool | None = None,
    ) -> dict[str, Any]:
        """GET /series/{series_ticker}/markets/{ticker}/candlesticks — historical
        OHLC price/volume for one market. start_ts/end_ts are unix seconds;
        period_interval is the candle width in MINUTES (e.g. 60 = hourly,
        1440 = daily). All three are required by the API — there are no defaults.
        """
        params: dict[str, Any] = {
            "start_ts": start_ts,
            "end_ts": end_ts,
            "period_interval": period_interval,
        }
        if include_latest_before_start is not None:
            params["include_latest_before_start"] = include_latest_before_start
        return self._get(
            f"/series/{series_ticker}/markets/{ticker}/candlesticks", params=params
        )

    def get_historical_candlesticks(
        self, ticker: str, start_ts: int, end_ts: int, period_interval: int
    ) -> dict[str, Any]:
        """Get a bounded historical-market candle window by market ticker.

        Historical markets can predate the live catalog.  Callers must provide
        an explicit bounded window; the task queue checkpoints windows instead
        of asking the upstream service for an unbounded history.
        """
        return self._get(
            f"/historical/markets/{ticker}/candlesticks",
            params={"start_ts": start_ts, "end_ts": end_ts, "period_interval": period_interval},
        )

    def get_candlesticks_batch(
        self,
        market_tickers: list[str],
        start_ts: int,
        end_ts: int,
        period_interval: int,
        include_latest_before_start: bool | None = None,
    ) -> dict[str, Any]:
        """GET /markets/candlesticks — batch candlesticks for several markets in
        one call, keyed by market_ticker in the response. Same required time
        params as get_candlesticks (period_interval in minutes).
        """
        params: dict[str, Any] = {
            "market_tickers": ",".join(market_tickers),
            "start_ts": start_ts,
            "end_ts": end_ts,
            "period_interval": period_interval,
        }
        if include_latest_before_start is not None:
            params["include_latest_before_start"] = include_latest_before_start
        return self._get("/markets/candlesticks", params=params)


class KalshiAuthenticatedClient(KalshiClient):
    """Kalshi GET client using per-request RSA-PSS headers.

    The request target intentionally excludes query parameters, following the
    documented Kalshi signed-message format: ``timestamp + method + path``.
    Authentication values are passed only to httpx headers and are excluded by
    the response observer's allow-list.
    """

    def __init__(
        self, *, access_key_id: str, private_key_pem_base64: str,
        clock_ms: Callable[[], int] | None = None, **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        if not access_key_id:
            raise ValueError("Kalshi access key id is required for authenticated reads")
        try:
            private_key_pem = base64.b64decode(private_key_pem_base64, validate=True)
            self._private_key = serialization.load_pem_private_key(private_key_pem, password=None)
        except (ValueError, TypeError) as exc:
            self.close()
            raise ValueError("Kalshi private key is not valid base64 PEM material") from exc
        self._access_key_id = access_key_id
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    def _request_headers(self, path: str) -> dict[str, str]:
        timestamp = str(self._clock_ms())
        message = f"{timestamp}GET{path}".encode("utf-8")
        signature = self._private_key.sign(
            message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        return {
            "KALSHI-ACCESS-KEY": self._access_key_id,
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode("ascii"),
        }

    def get_restricted(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute one authenticated read-only Kalshi endpoint."""
        return self._get(path, params=params)

    def iter_restricted_pages(
        self, path: str, params: dict[str, Any] | None = None, limit: int = 200
    ) -> Iterator[dict[str, Any]]:
        """Cursor-walk an authenticated response while preserving every page."""
        yield from self.iter_public_pages(path, params=params, limit=limit)
