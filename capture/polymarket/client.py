"""Raw client for Polymarket's public Gamma API.

Polymarket is several APIs, not one (docs.polymarket.com): Gamma
(metadata/discovery — PolymarketClient below), CLOB (order book, prices,
historical timeseries and order management — PolymarketClobClient below), and
Data, Relayer, Bridge and Perpetuals hosts. This module covers public
Gamma/CLOB adapters. Other documented GET-only routes are registered separately
and can be preserved in restricted storage behind an explicit local feature
flag. No collector has a mutating HTTP method.

CLOB reads (confirmed against a live call 2026-08-23, base https://clob.polymarket.com):
  - Keyed by ERC-1155 token id, NOT conditionId. A Gamma market's `clobTokenIds`
    field is a JSON-encoded *string* of the two token ids (yes/no outcome
    tokens) — parse it, then feed a token id to these endpoints.
  - GET /book?token_id=... -> {market, asset_id, timestamp, bids, asks,
    tick_size, last_trade_price, ...}. Single snapshot, no pagination.
  - GET /prices-history?market=<token_id>&fidelity=<minutes> with EITHER
    interval=<1m|1h|1d|1w|max> OR startTs/endTs (unix seconds) ->
    {"history": [{"t": <unix>, "p": <price>}, ...]}. This is the price/volume
    timeline that feeds the evidence package (roadmap step 4) — Polymarket's
    equivalent of Kalshi candlesticks.
  - Public reads need no API key; only order placement (out of scope) is signed.

Confirmed against Polymarket's own docs and the Polymarket/agent-skills
reference repo:
  - Base URL: https://gamma-api.polymarket.com
  - No API key needed for /markets and /events (read-only discovery data).
  - Pagination is offset-based, not cursor-based: `limit` + `offset`. Most
    client libraries do NOT paginate automatically — you loop yourself.
  - Gamma controls the effective page size independently of the requested
    `limit`; the collector advances by the number of records actually returned.
    Catalogue routes reject deep offsets and direct callers to their keyset
    counterparts, which the scheduler captures separately.
  - Rate limit for unauthenticated Gamma reads is documented at roughly
    60 requests/minute — much tighter than Kalshi's thousands/10s, and easy
    to blow through during a full backfill since 500-row pages over a large
    catalog can mean dozens of consecutive calls. `_min_interval` below
    paces requests to stay under that even before a 429 ever happens,
    rather than only reacting after the fact.
  - `active=true&closed=false` is the conventional filter for "markets you'd
    actually want to monitor right now"; omit both to also capture closed/
    settled markets for the historical record. This client defaults to
    capturing everything (no active/closed filter) since the brief is
    "absolutely all the data" — set active_only=True for the lighter
    "currently tradeable" pull instead, e.g. for a faster poll cadence once
    the full backfill is done.
  - `outcomes` and `outcomePrices` in the market payload are JSON-encoded
    *strings*, not native arrays (a documented common gotcha) — stored as-is
    here since raw capture shouldn't reshape anything; the structured layer
    built on top of this raw table is where that gets parsed.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Iterator

import httpx

from ..config import settings
from ..http_observation import HttpObservation


class PolymarketClient:
    def __init__(self, base_url: str | None = None, min_interval_seconds: float = 1.0, response_observer: Callable[[HttpObservation], None] | None = None) -> None:
        self._client = httpx.Client(
            base_url=base_url or settings.polymarket_gamma_url,
            timeout=settings.request_timeout_seconds,
            headers={"User-Agent": "prediction-capture/0.1"},
        )
        # ~60 req/min documented for unauthenticated Gamma reads -> default
        # to 1 request/second so a full backfill doesn't lean on 429 retries
        # as its primary rate-limiting strategy. Injectable (not a class
        # constant) so tests can set this to 0 and stay fast.
        self._min_interval_seconds = min_interval_seconds
        self._last_request_at: float = 0.0
        self._response_observer = response_observer

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PolymarketClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._min_interval_seconds:
            time.sleep(self._min_interval_seconds - elapsed)
        self._last_request_at = time.monotonic()

    def _observe(self, path: str, params: dict[str, Any] | None, resp: httpx.Response) -> Any | None:
        try:
            parsed = resp.json()
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if self._response_observer is not None:
            allowed = {key: value for key, value in resp.headers.items() if key.lower() in {"content-type", "etag", "last-modified", "cache-control", "retry-after"}}
            self._response_observer(HttpObservation(
                endpoint_key=f"polymarket.gamma:GET:{path}", request_url=str(resp.request.url), request_parameters=params or {},
                http_status=resp.status_code, content_type=resp.headers.get("content-type"), headers=allowed,
                body=resp.content, json_body=parsed,
            ))
        return parsed

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_exc: Exception | None = None
        for attempt in range(settings.max_retries):
            self._throttle()
            try:
                resp = self._client.get(path, params=params)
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
            return parsed

        assert last_exc is not None
        raise last_exc

    def iter_markets(self, active_only: bool = False) -> Iterator[dict[str, Any]]:
        yield from self._iter_offset("/markets", active_only=active_only)

    def iter_events(self, active_only: bool = False) -> Iterator[dict[str, Any]]:
        yield from self._iter_offset("/events", active_only=active_only)

    def get_public(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Execute a registry-approved Gamma public read without projection."""
        return self._get(path, params=params)

    def iter_public_pages(
        self, path: str, params: dict[str, Any] | None = None, page_size: int | None = None,
        max_offset: int | None = None,
    ) -> Iterator[Any]:
        """Offset-walk a public Gamma list endpoint, yielding raw pages.

        Gamma may cap the requested limit, so progress follows the number of
        records actually returned and completes only after an empty page.
        """
        offset = int((params or {}).get("offset", 0))
        limit = page_size or settings.polymarket_page_size
        base = {key: value for key, value in (params or {}).items() if key not in {"offset", "limit"}}
        while True:
            if max_offset is not None and offset > max_offset:
                return
            query = {**base, "limit": limit, "offset": offset}
            page = self._get(path, params=query)
            yield page
            batch = page if isinstance(page, list) else page.get("data", []) if isinstance(page, dict) else []
            if not isinstance(batch, list) or not batch:
                return
            offset += len(batch)

    def _iter_offset(self, path: str, active_only: bool) -> Iterator[dict[str, Any]]:
        """Offset-paginate a Gamma list endpoint. Advances by the number of rows
        actually returned (NOT the requested limit — Gamma caps pages at 100
        regardless) and stops only on an empty page, so no rows are skipped or
        cut off however the server caps page size. See the class docstring.
        """
        offset = 0
        limit = settings.polymarket_page_size
        while True:
            params: dict[str, Any] = {"limit": limit, "offset": offset}
            if active_only:
                params["active"] = "true"
                params["closed"] = "false"

            page = self._get(path, params=params)
            # Gamma returns a bare list, not an {items, cursor} envelope.
            batch = page if isinstance(page, list) else page.get("data", [])
            if not batch:
                break
            yield from batch
            offset += len(batch)


class PolymarketClobClient:
    """Public read client for Polymarket's CLOB (order book + price history).

    Separate host from Gamma (see config.polymarket_clob_url). Reads only —
    order placement and any signed endpoint is out of scope. Same throttle/
    retry shape as PolymarketClient; CLOB read limits are looser than Gamma's,
    so the default interval is smaller.
    """

    def __init__(self, base_url: str | None = None, min_interval_seconds: float = 0.25, response_observer: Callable[[HttpObservation], None] | None = None) -> None:
        self._client = httpx.Client(
            base_url=base_url or settings.polymarket_clob_url,
            timeout=settings.request_timeout_seconds,
            headers={"User-Agent": "prediction-capture/0.1"},
        )
        self._min_interval_seconds = min_interval_seconds
        self._last_request_at: float = 0.0
        self._response_observer = response_observer

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PolymarketClobClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._min_interval_seconds:
            time.sleep(self._min_interval_seconds - elapsed)
        self._last_request_at = time.monotonic()

    def _observe(self, path: str, params: dict[str, Any] | None, resp: httpx.Response) -> Any | None:
        try:
            parsed = resp.json()
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if self._response_observer is not None:
            allowed = {key: value for key, value in resp.headers.items() if key.lower() in {"content-type", "etag", "last-modified", "cache-control", "retry-after"}}
            self._response_observer(HttpObservation(
                endpoint_key=f"polymarket.clob:GET:{path}", request_url=str(resp.request.url), request_parameters=params or {},
                http_status=resp.status_code, content_type=resp.headers.get("content-type"), headers=allowed,
                body=resp.content, json_body=parsed,
            ))
        return parsed

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_exc: Exception | None = None
        for attempt in range(settings.max_retries):
            self._throttle()
            try:
                resp = self._client.get(path, params=params)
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
            return parsed

        assert last_exc is not None
        raise last_exc

    def get_public(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Execute a registry-approved public CLOB GET without projection."""
        return self._get(path, params=params)

    def get_book(self, token_id: str) -> dict[str, Any]:
        """GET /book — a point-in-time snapshot of the full order book (all
        resting bids/asks) for one outcome token.
        """
        return self._get("/book", params={"token_id": token_id})

    def get_prices_history(
        self,
        token_id: str,
        *,
        interval: str | None = None,
        start_ts: int | None = None,
        end_ts: int | None = None,
        fidelity: int | None = None,
    ) -> dict[str, Any]:
        """GET /prices-history — the historical price timeseries for one token.

        Pass EITHER `interval` (one of 1m/1h/1d/1w/max) OR an explicit
        start_ts/end_ts window (unix seconds); `fidelity` is the sample spacing
        in minutes. The token id goes in the `market` query param (Polymarket's
        naming — it's the token id, not the conditionId).
        """
        if interval is None and start_ts is None and end_ts is None:
            raise ValueError("pass interval, or start_ts/end_ts")
        params: dict[str, Any] = {"market": token_id}
        if interval is not None:
            params["interval"] = interval
        if start_ts is not None:
            params["startTs"] = start_ts
        if end_ts is not None:
            params["endTs"] = end_ts
        if fidelity is not None:
            params["fidelity"] = fidelity
        return self._get("/prices-history", params=params)
