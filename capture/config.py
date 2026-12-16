"""Shared configuration for public and explicitly enabled restricted reads.

The default runtime performs public collection only. Restricted collection is
off unless RESTRICTED_CAPTURE_ENABLED is set, and Kalshi signed GETs also need
their two runtime-only credential variables. Secrets are never database
configuration or captured request metadata.
"""
from __future__ import annotations

import os
import base64
import binascii
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    kalshi_database_url: str = os.environ.get(
        "KALSHI_DATABASE_URL", "postgresql://kalshi_app:kalshi_app_dev@localhost:5432/kalshi"
    )
    polymarket_database_url: str = os.environ.get(
        "POLYMARKET_DATABASE_URL", "postgresql://polymarket_app:polymarket_app_dev@localhost:5432/polymarket"
    )
    kalshi_base_url: str = os.environ.get(
        "KALSHI_BASE_URL", "https://external-api.kalshi.com/trade-api/v2"
    )
    polymarket_gamma_url: str = os.environ.get(
        "POLYMARKET_GAMMA_URL", "https://gamma-api.polymarket.com"
    )
    # CLOB is a separate host from Gamma: order book + price history live here,
    # keyed by ERC-1155 token id (the `clobTokenIds` on a Gamma market payload),
    # not by conditionId. Public read endpoints (/book, /prices-history) need no
    # key — only order placement (out of scope) is authenticated.
    polymarket_clob_url: str = os.environ.get(
        "POLYMARKET_CLOB_URL", "https://clob.polymarket.com"
    )
    request_timeout_seconds: float = float(os.environ.get("REQUEST_TIMEOUT_SECONDS", "15"))
    max_retries: int = int(os.environ.get("MAX_RETRIES", "3"))
    kalshi_access_key_id: str = os.environ.get("KALSHI_ACCESS_KEY_ID", "")
    kalshi_private_key_pem_base64: str = os.environ.get("KALSHI_PRIVATE_KEY_PEM_BASE64", "")
    restricted_capture_enabled: bool = os.environ.get("RESTRICTED_CAPTURE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}

    # Kalshi's documented page size ceiling for /markets is 1000. Polymarket's
    # Gamma docs SAY 500, but the live API caps every page at 100 regardless of
    # the requested limit (verified 2026-08-23) — so request 100 and let the
    # client's offset loop advance by rows actually returned (see client.py).
    kalshi_page_size: int = 1000
    polymarket_page_size: int = 100

    @property
    def has_kalshi_restricted_credentials(self) -> bool:
        if not self.kalshi_access_key_id or not self.kalshi_private_key_pem_base64:
            return False
        try:
            base64.b64decode(self.kalshi_private_key_pem_base64, validate=True)
        except (ValueError, binascii.Error):
            return False
        return True


settings = Settings()
