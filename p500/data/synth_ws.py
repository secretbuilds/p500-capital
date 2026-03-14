"""SynthWSClient: percentiles, lp, up-down, vol.

WebSocket-first client for Synth's probabilistic forecasting API.
Subscribes to insight channels per ticker and caches latest data.
Falls back to REST when WebSocket is unavailable.

Protocol:
- WS URL: wss://api.synthdata.co/ws
- Auth: query param ?apikey=KEY
- Subscribe: {"action": "subscribe", "asset": "AAPL", "channels": [...]}
- Data: {"type": "<channel>", "asset": "<ticker>", "data": {...}}
- REST: https://api.synthdata.co/insights/<endpoint>?asset=AAPL&horizon=24h

See: synth_api_reference.md for full endpoint list.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Final

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, WebSocketException

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WS_URL: Final[str] = "wss://api.synthdata.co/ws"
REST_BASE_URL: Final[str] = "https://api.synthdata.co"
REQUEST_TIMEOUT_SECONDS: Final[float] = 10.0

DEFAULT_CHANNELS: Final[tuple[str, ...]] = (
    "prediction_percentiles",
    "lp_probabilities",
    "polymarket_up_down",
    "volatility",
)

# The 9 percentile levels Synth reports
PERCENTILE_LEVELS: Final[tuple[float, ...]] = (
    0.5, 5.0, 20.0, 35.0, 50.0, 65.0, 80.0, 95.0, 99.5,
)

# Channel name -> REST endpoint path mapping
_CHANNEL_TO_REST_PATH: Final[dict[str, str]] = {
    "prediction_percentiles": "/insights/prediction-percentiles",
    "lp_probabilities": "/insights/lp-probabilities",
    "polymarket_up_down": "/insights/polymarket/up-down/daily",
    "volatility": "/insights/volatility",
}


# ---------------------------------------------------------------------------
# Per-ticker cache (immutable replacement on update)
# ---------------------------------------------------------------------------


def _empty_ticker_cache() -> dict[str, object]:
    """Create a fresh per-ticker cache with all channels set to None."""
    return {
        "prediction_percentiles": None,
        "lp_probabilities": None,
        "polymarket_up_down": None,
        "volatility": None,
        "last_update": None,
    }


# ---------------------------------------------------------------------------
# Message parsing helpers
# ---------------------------------------------------------------------------


def _parse_percentiles(data: dict | list | object) -> list[tuple[float, float]] | None:
    """Extract (percentile_level, value) tuples from API response data.

    Synth returns percentiles in various formats. This normalizes to a
    sorted list of (level, value) tuples.
    """
    if data is None:
        return None

    # Format 1: {"percentiles": {"0.5": 123.4, "5": 125.0, ...}}
    if isinstance(data, dict):
        percentiles_map = data.get("percentiles")
        if isinstance(percentiles_map, dict):
            result: list[tuple[float, float]] = []
            for level_str, value in percentiles_map.items():
                try:
                    result.append((float(level_str), float(value)))
                except (ValueError, TypeError):
                    continue
            return sorted(result, key=lambda t: t[0]) if result else None

        # Format 2: list of {"percentile": 0.5, "value": 123.4}
        items = data.get("data")
        if isinstance(items, list):
            return _parse_percentile_list(items)

    # Format 3: raw list of dicts
    if isinstance(data, list):
        return _parse_percentile_list(data)

    return None


def _parse_percentile_list(items: list) -> list[tuple[float, float]] | None:
    """Parse a list of percentile items into (level, value) tuples."""
    result: list[tuple[float, float]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        level = item.get("percentile") or item.get("level")
        value = item.get("value") or item.get("price")
        if level is not None and value is not None:
            try:
                result.append((float(level), float(value)))
            except (ValueError, TypeError):
                continue
    return sorted(result, key=lambda t: t[0]) if result else None


def _parse_up_down(data: dict | list | None) -> float | None:
    """Extract up probability from polymarket up-down response.

    Returns the Synth-estimated up probability as a float in [0, 1].
    """
    if data is None or not isinstance(data, dict):
        return None

    # Try direct field
    prob = data.get("synth_probability_up")
    if prob is not None:
        try:
            return float(prob)
        except (ValueError, TypeError):
            pass

    # Try nested in data
    inner = data.get("data")
    if isinstance(inner, dict):
        prob = inner.get("synth_probability_up")
        if prob is not None:
            try:
                return float(prob)
            except (ValueError, TypeError):
                pass

    return None


# ---------------------------------------------------------------------------
# SynthWSClient
# ---------------------------------------------------------------------------


class SynthWSClient:
    """WebSocket client for Synth probabilistic forecasting API.

    Subscribes to insight channels per ticker, caches latest data,
    and provides synchronous read access. Falls back to REST when
    WebSocket is unavailable.

    Implements WSClientProtocol for use with WSManager.
    """

    def __init__(self, api_key: str) -> None:
        self._api_key: str = api_key
        self._ws: ClientConnection | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._connected: bool = False

        # Per-ticker caches: {ticker: {channel: data, ...}}
        self._caches: dict[str, dict[str, object]] = {}

        # Subscriptions tracking: {ticker: [channel, ...]}
        self._subscriptions: dict[str, list[str]] = {}

    # -- WSClientProtocol interface -----------------------------------------

    @property
    def last_update_time(self) -> datetime | None:
        """Most recent update time across all tickers."""
        latest: datetime | None = None
        for cache in self._caches.values():
            ts = cache.get("last_update")
            if isinstance(ts, datetime):
                if latest is None or ts > latest:
                    latest = ts
        return latest

    async def connect(self) -> None:
        """Establish WebSocket connection and run the read loop.

        This is a long-lived coroutine that blocks while the connection
        is alive. Returns when the connection closes gracefully.
        Raises on connection failure.
        """
        url = f"{WS_URL}?apikey={self._api_key}"
        logger.info("Connecting to Synth WebSocket at %s", WS_URL)

        try:
            async with websockets.connect(url) as ws:
                self._ws = ws
                self._connected = True
                logger.info("Synth WebSocket connected")

                # Re-subscribe to any previously tracked tickers
                for ticker, channels in self._subscriptions.items():
                    await self._send_subscribe(ws, ticker, channels)

                # Read loop — blocks until disconnect
                await self._read_loop(ws)

        except asyncio.CancelledError:
            raise
        except (ConnectionClosed, WebSocketException) as exc:
            logger.warning("Synth WebSocket connection closed: %s", exc)
            raise
        except Exception as exc:
            logger.exception("Synth WebSocket unexpected error: %s", exc)
            raise
        finally:
            self._ws = None
            self._connected = False

    async def disconnect(self) -> None:
        """Gracefully close the WebSocket connection."""
        self._connected = False

        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                logger.debug("Error closing Synth WebSocket", exc_info=True)
            self._ws = None

        if self._read_task is not None:
            self._read_task.cancel()
            try:
                await self._read_task
            except asyncio.CancelledError:
                pass
            self._read_task = None

        logger.info("Synth WebSocket disconnected")

    def is_connected(self) -> bool:
        """Return True if the WebSocket connection is active."""
        return self._connected and self._ws is not None

    # -- Subscription -------------------------------------------------------

    async def subscribe(
        self,
        ticker: str,
        channels: list[str] | None = None,
    ) -> None:
        """Subscribe to data channels for a ticker.

        If the WebSocket is connected, sends the subscribe message
        immediately. Otherwise, stores the subscription for when
        connect() is called.

        Args:
            ticker: Asset ticker (e.g., "AAPL", "BTC").
            channels: Channel names to subscribe to.
                      Defaults to all four channels.
        """
        resolved_channels = list(channels) if channels else list(DEFAULT_CHANNELS)
        self._subscriptions[ticker] = resolved_channels

        # Initialize cache for this ticker
        if ticker not in self._caches:
            self._caches[ticker] = _empty_ticker_cache()

        # Send subscribe if connected
        if self._ws is not None and self._connected:
            await self._send_subscribe(self._ws, ticker, resolved_channels)

    # -- Cache reads (synchronous, non-blocking) ----------------------------

    def get_percentiles(self, ticker: str) -> list[tuple[float, float]] | None:
        """Return cached 9-point percentile data for a ticker.

        Returns a sorted list of (percentile_level, value) tuples,
        or None if no data is cached.
        """
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        raw = cache.get("prediction_percentiles")
        if raw is None:
            return None
        # Data is already parsed on receipt
        if isinstance(raw, list):
            return raw
        return None

    def get_lp_probs(self, ticker: str) -> dict | None:
        """Return cached LP probability data for a ticker."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        data = cache.get("lp_probabilities")
        return data if isinstance(data, dict) else None

    def get_up_down(self, ticker: str) -> float | None:
        """Return cached up/down probability for a ticker."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        data = cache.get("polymarket_up_down")
        return data if isinstance(data, float) else None

    def get_volatility(self, ticker: str) -> dict | None:
        """Return cached volatility data for a ticker."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        data = cache.get("volatility")
        return data if isinstance(data, dict) else None

    def last_update_time_for(self, ticker: str) -> datetime | None:
        """Return the last update time for a specific ticker."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        ts = cache.get("last_update")
        return ts if isinstance(ts, datetime) else None

    # -- REST fallback ------------------------------------------------------

    async def get_percentiles_rest(
        self,
        ticker: str,
        horizon: str = "24h",
    ) -> list[tuple[float, float]] | None:
        """Fetch percentile data via REST API as fallback.

        Uses GET /insights/prediction-percentiles?asset=TICKER&horizon=HORIZON.
        Returns parsed (percentile_level, value) tuples, or None on failure.
        """
        path = f"/insights/prediction-percentiles?asset={ticker}&horizon={horizon}"
        data = await self._rest_fetch(path)
        if data is None:
            return None

        parsed = _parse_percentiles(data)
        if parsed is not None:
            # Update cache with REST data
            self._update_cache(ticker, "prediction_percentiles", parsed)
        return parsed

    async def get_lp_probs_rest(
        self,
        ticker: str,
        horizon: str = "24h",
    ) -> dict | None:
        """Fetch LP probabilities via REST as fallback."""
        path = f"/insights/lp-probabilities?asset={ticker}&horizon={horizon}"
        data = await self._rest_fetch(path)
        if data is not None and isinstance(data, dict):
            self._update_cache(ticker, "lp_probabilities", data)
        return data if isinstance(data, dict) else None

    async def get_up_down_rest(self, ticker: str) -> float | None:
        """Fetch polymarket up-down probability via REST as fallback."""
        path = f"/insights/polymarket/up-down/daily?asset={ticker}"
        data = await self._rest_fetch(path)
        if data is None:
            return None

        prob = _parse_up_down(data)
        if prob is not None:
            self._update_cache(ticker, "polymarket_up_down", prob)
        return prob

    async def get_volatility_rest(
        self,
        ticker: str,
        horizon: str = "24h",
    ) -> dict | None:
        """Fetch volatility data via REST as fallback."""
        path = f"/insights/volatility?asset={ticker}&horizon={horizon}"
        data = await self._rest_fetch(path)
        if data is not None and isinstance(data, dict):
            self._update_cache(ticker, "volatility", data)
        return data if isinstance(data, dict) else None

    # -- Internal: WebSocket communication ----------------------------------

    async def _send_subscribe(
        self,
        ws: ClientConnection,
        ticker: str,
        channels: list[str],
    ) -> None:
        """Send a subscribe message over the WebSocket."""
        msg = json.dumps({
            "action": "subscribe",
            "asset": ticker,
            "channels": channels,
        })
        try:
            await ws.send(msg)
            logger.info(
                "Subscribed to Synth channels for %s: %s",
                ticker,
                channels,
            )
        except Exception:
            logger.warning(
                "Failed to send subscribe for %s",
                ticker,
                exc_info=True,
            )

    async def _read_loop(self, ws: ClientConnection) -> None:
        """Read messages from the WebSocket and route to caches."""
        async for raw_msg in ws:
            if not self._connected:
                break
            self._process_message(raw_msg)

    def _process_message(self, raw: str | bytes) -> None:
        """Parse an incoming WebSocket message and route to cache."""
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Malformed Synth WS message: %s", raw[:200])
            return

        if not isinstance(msg, dict):
            logger.debug("Unexpected Synth WS message format: %s", type(msg))
            return

        # Route based on message type/channel
        msg_type = msg.get("type") or msg.get("channel")
        ticker = msg.get("asset") or msg.get("ticker")
        data = msg.get("data")

        if msg_type is None or ticker is None:
            # Could be a status/heartbeat message
            logger.debug("Synth WS non-data message: %s", msg.get("type", "unknown"))
            return

        self._route_message(ticker, msg_type, data, msg)

    def _route_message(
        self,
        ticker: str,
        channel: str,
        data: object,
        full_msg: dict,
    ) -> None:
        """Route a parsed message to the appropriate cache slot."""
        if channel == "prediction_percentiles":
            parsed = _parse_percentiles(data if data is not None else full_msg)
            if parsed is not None:
                self._update_cache(ticker, channel, parsed)

        elif channel == "lp_probabilities":
            cache_data = data if isinstance(data, dict) else full_msg
            self._update_cache(ticker, channel, cache_data)

        elif channel == "polymarket_up_down":
            prob = _parse_up_down(data if isinstance(data, dict) else full_msg)
            if prob is not None:
                self._update_cache(ticker, channel, prob)

        elif channel == "volatility":
            cache_data = data if isinstance(data, dict) else full_msg
            self._update_cache(ticker, channel, cache_data)

        else:
            logger.debug("Unknown Synth channel: %s for %s", channel, ticker)

    def _update_cache(
        self,
        ticker: str,
        channel: str,
        data: object,
    ) -> None:
        """Update a cache slot for a ticker with new data.

        Creates a new cache dict (immutable update pattern).
        """
        old_cache = self._caches.get(ticker, _empty_ticker_cache())
        new_cache = {
            **old_cache,
            channel: data,
            "last_update": datetime.now(tz=timezone.utc),
        }
        self._caches[ticker] = new_cache

    # -- Internal: REST communication ---------------------------------------

    async def _rest_fetch(self, path: str) -> dict | list | None:
        """Make an authenticated GET request to the Synth REST API.

        Returns parsed JSON (dict or list), or None on failure.
        """
        url = f"{REST_BASE_URL}{path}"
        headers = {
            "Authorization": f"Apikey {self._api_key}",
            "Accept": "application/json",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")

        loop = asyncio.get_running_loop()
        try:
            raw_response: bytes = await loop.run_in_executor(
                None,
                lambda: urllib.request.urlopen(
                    req, timeout=REQUEST_TIMEOUT_SECONDS
                ).read(),
            )
            return json.loads(raw_response)
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
            logger.warning("Synth REST request failed for %s: %s", path, exc)
            return None
