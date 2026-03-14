"""Unusual Whales REST client with fail-safe neutral sentinel.

Optional data source for options flow sentiment. Returns "neutral"
when API key is missing, API is unreachable, or data is unexpected.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Final

logger = logging.getLogger(__name__)

VALID_SENTIMENTS: Final[frozenset[str]] = frozenset(
    {"strongly_bullish", "bullish", "neutral", "bearish", "strongly_bearish"}
)

NEUTRAL: Final[str] = "neutral"
RATE_LIMIT_SECONDS: Final[float] = 5.0
REQUEST_TIMEOUT_SECONDS: Final[float] = 10.0


class UWClient:
    """Unusual Whales options flow client with fail-safe defaults."""

    BASE_URL: Final[str] = "https://api.unusualwhales.com/api"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key: str | None = api_key if api_key else None
        self._rate_lock = asyncio.Lock()
        self._last_request_time: float = 0.0

    async def _wait_for_rate_limit(self) -> None:
        """Enforce minimum interval between requests."""
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_time
            if elapsed < RATE_LIMIT_SECONDS:
                await asyncio.sleep(RATE_LIMIT_SECONDS - elapsed)
            self._last_request_time = time.monotonic()

    async def _fetch(self, path: str) -> dict | None:
        """Make an authenticated GET request. Returns parsed JSON or None."""
        if not self._api_key:
            return None

        await self._wait_for_rate_limit()

        url = f"{self.BASE_URL}{path}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")

        loop = asyncio.get_running_loop()
        try:
            response: bytes = await loop.run_in_executor(
                None,
                lambda: urllib.request.urlopen(
                    req, timeout=REQUEST_TIMEOUT_SECONDS
                ).read(),
            )
            return json.loads(response)
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
            logger.warning("UW API request failed for %s: %s", path, exc)
            return None

    async def get_flow_sentiment(self, ticker: str) -> str:
        """Return options flow sentiment for a ticker.

        Always returns a valid sentiment string. Defaults to "neutral"
        on any error, missing key, or unexpected response.
        """
        if not self._api_key:
            return NEUTRAL

        data = await self._fetch(f"/stock/{ticker}/flow-sentiment")
        if data is None:
            return NEUTRAL

        sentiment = data.get("sentiment", NEUTRAL)
        if sentiment not in VALID_SENTIMENTS:
            logger.warning("UW returned unexpected sentiment: %s", sentiment)
            return NEUTRAL

        return sentiment

    async def get_dark_pool(self, ticker: str) -> dict | None:
        """Return dark pool data for a ticker, or None if unavailable."""
        return await self._fetch(f"/stock/{ticker}/dark-pool")
