"""Small generic GET-only client for documented source hosts.

It exists for provider surfaces which publish a read contract but do not merit
a projection-specific client yet.  The request remains append-only and the
caller supplies the registry endpoint key, so changing a host never aliases
one endpoint's evidence to another.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

import httpx

from .config import settings
from .http_observation import HttpObservation


class GenericReadClient:
    """Issue only a documented GET and preserve its exact upstream response."""

    def __init__(
        self, *, host: str, endpoint_key: str,
        response_observer: Callable[[HttpObservation], None] | None = None,
        min_interval_seconds: float = 1.0,
    ) -> None:
        if not host or "/" in host or "://" in host:
            raise ValueError(f"invalid documented API host: {host!r}")
        self._endpoint_key = endpoint_key
        self._response_observer = response_observer
        self._min_interval_seconds = min_interval_seconds
        self._last_request_at = 0.0
        self._client = httpx.Client(
            base_url=f"https://{host}", timeout=settings.request_timeout_seconds,
            headers={"User-Agent": "prediction-capture/0.1"},
        )

    def __enter__(self) -> "GenericReadClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _throttle(self) -> None:
        remaining = self._min_interval_seconds - (time.monotonic() - self._last_request_at)
        if remaining > 0:
            time.sleep(remaining)
        self._last_request_at = time.monotonic()

    def get(self, path: str, *, parameters: dict[str, Any] | None = None) -> Any:
        if not path.startswith("/"):
            raise ValueError(f"documented path must start with '/': {path!r}")
        last_transport_error: Exception | None = None
        for attempt in range(settings.max_retries):
            self._throttle()
            try:
                response = self._client.get(path, params=parameters)
            except httpx.TransportError as exc:
                last_transport_error = exc
                time.sleep(2**attempt)
                continue
            try:
                payload = response.json()
            except (ValueError, json.JSONDecodeError):
                payload = None
            if self._response_observer is not None:
                allowed = {
                    key: value for key, value in response.headers.items()
                    if key.lower() in {"content-type", "etag", "last-modified", "cache-control", "retry-after"}
                }
                self._response_observer(HttpObservation(
                    endpoint_key=self._endpoint_key, request_url=str(response.request.url),
                    request_parameters=parameters or {}, http_status=response.status_code,
                    content_type=response.headers.get("content-type"), headers=allowed,
                    body=response.content, json_body=payload,
                ))
            if response.status_code == 429:
                time.sleep(float(response.headers.get("Retry-After", 2**attempt)))
                continue
            response.raise_for_status()
            return payload
        if last_transport_error is not None:
            raise last_transport_error
        raise RuntimeError(f"{self._endpoint_key} exceeded retry budget after rate limiting")
