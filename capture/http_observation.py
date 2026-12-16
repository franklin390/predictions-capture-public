"""Transport-neutral immutable record of an upstream HTTP response."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HttpObservation:
    endpoint_key: str
    request_url: str
    request_parameters: dict[str, Any]
    http_status: int
    content_type: str | None
    headers: dict[str, str]
    body: bytes
    json_body: Any | None
