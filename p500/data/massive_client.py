"""Massive.com (formerly Polygon.io) WebSocket-first data client.

WebSocket streaming (trades, quotes, minute aggregates) via raw websockets.
Local indicator computation (RSI, SMA). REST for news only.

Protocol: Polygon.io WebSocket (wss://socket.polygon.io/stocks)
Auth: post-connect JSON message {"action": "auth", "params": "<API_KEY>"}
Subscribe: {"action": "subscribe", "params": "T.AAPL,Q.AAPL,AM.AAPL"}
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Final

import websockets
from websockets.asyncio.client import ClientConnection

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WS_URL: Final[str] = "wss://socket.polygon.io/stocks"
NEWS_API_URL: Final[str] = "https://api.polygon.io/v2/reference/news"
RECONNECT_DELAY_SECONDS: Final[float] = 5.0
REQUEST_TIMEOUT_SECONDS: Final[float] = 10.0

# Rolling window sizes for technical indicators
RSI_PERIOD: Final[int] = 14
SMA_SHORT_PERIOD: Final[int] = 50
SMA_LONG_PERIOD: Final[int] = 200
MAX_CLOSE_HISTORY: Final[int] = 250  # enough for SMA(200) + buffer


# ---------------------------------------------------------------------------
# PreMarketSignal dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreMarketSignal:
    """Pre-market gap signal computed from cached WebSocket trade data."""

    ticker: str
    previous_close: float
    premarket_price: float
    gap_pct: float  # (premarket - prev_close) / prev_close * 100
    premarket_volume: int
    premarket_high: float
    premarket_low: float
    timestamp: str


# ---------------------------------------------------------------------------
# Pure computation functions (testable without WebSocket)
# ---------------------------------------------------------------------------


def compute_rsi(closes: deque[float], period: int = RSI_PERIOD) -> float | None:
    """Compute RSI from a deque of close prices.

    Uses simple average of gains/losses over the last `period` deltas.
    Returns None if insufficient data or zero movement.
    """
    if len(closes) < period + 1:
        return None

    recent = list(closes)[-period - 1 :]
    gains: list[float] = []
    losses: list[float] = []

    for i in range(1, len(recent)):
        delta = recent[i] - recent[i - 1]
        if delta > 0:
            gains.append(delta)
            losses.append(0.0)
        elif delta < 0:
            gains.append(0.0)
            losses.append(abs(delta))
        else:
            gains.append(0.0)
            losses.append(0.0)

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_gain == 0.0 and avg_loss == 0.0:
        return None  # No movement — RSI undefined

    if avg_loss == 0.0:
        return 100.0

    if avg_gain == 0.0:
        return 0.0

    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_sma(closes: deque[float], period: int) -> float | None:
    """Compute simple moving average from a deque of close prices.

    Uses the last `period` values. Returns None if insufficient data.
    """
    if len(closes) < period:
        return None

    recent = list(closes)[-period:]
    return sum(recent) / period


# ---------------------------------------------------------------------------
# Internal cache types (plain dicts for asyncio single-thread safety)
# ---------------------------------------------------------------------------


def _empty_ticker_cache() -> dict:
    """Create fresh per-ticker cache structure."""
    return {
        "latest_quote": None,
        "latest_trade": None,
        "closes": deque(maxlen=MAX_CLOSE_HISTORY),
        "premarket_trades": deque(maxlen=500),
        "previous_close": None,
    }


# ---------------------------------------------------------------------------
# MassiveClient
# ---------------------------------------------------------------------------


class MassiveClient:
    """WebSocket-first Massive.com (Polygon.io) data client.

    Primary data path: WebSocket streaming of trades, quotes, minute aggs.
    Technical indicators computed locally from streamed data.
    REST used only for news.
    """

    def __init__(self, api_key: str) -> None:
        self._api_key: str = api_key
        self._ws: ClientConnection | None = None
        self._ws_task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._tickers: list[str] = []

        # Per-ticker caches: ticker -> cache dict
        self._caches: dict[str, dict] = {}

    # -- Cache access (synchronous, single-thread safe via asyncio) ---------

    def _ensure_cache(self, ticker: str) -> dict:
        """Get or create the cache entry for a ticker."""
        if ticker not in self._caches:
            self._caches[ticker] = _empty_ticker_cache()
        return self._caches[ticker]

    def get_latest_quote(self, ticker: str) -> dict | None:
        """Return latest bid/ask/mid from WebSocket cache, or None."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        return cache["latest_quote"]

    def get_latest_trade(self, ticker: str) -> dict | None:
        """Return latest trade price/size from WebSocket cache, or None."""
        cache = self._caches.get(ticker)
        if cache is None:
            return None
        return cache["latest_trade"]

    def get_premarket_signal(self, ticker: str) -> PreMarketSignal | None:
        """Compute PreMarketSignal from cached trade data.

        Requires previous_close to be set (from previous day's last
        minute aggregate) and at least one pre-market trade.
        """
        cache = self._caches.get(ticker)
        if cache is None:
            return None

        previous_close = cache.get("previous_close")
        premarket_trades = cache.get("premarket_trades", [])

        if previous_close is None or not premarket_trades:
            return None

        latest_trade = premarket_trades[-1]
        premarket_price = latest_trade["price"]
        gap_pct = (premarket_price - previous_close) / previous_close * 100.0

        prices = [t["price"] for t in premarket_trades]
        volumes = [t["size"] for t in premarket_trades]

        return PreMarketSignal(
            ticker=ticker,
            previous_close=previous_close,
            premarket_price=premarket_price,
            gap_pct=gap_pct,
            premarket_volume=sum(volumes),
            premarket_high=max(prices),
            premarket_low=min(prices),
            timestamp=latest_trade.get(
                "timestamp",
                datetime.now(tz=timezone.utc).isoformat(),
            ),
        )

    def get_technical_indicators(self, ticker: str) -> dict:
        """Compute RSI(14), SMA(50), SMA(200) from cached minute closes.

        Returns dict with keys: rsi_14, sma_50, sma_200, sma_crossover.
        Values are None when insufficient data.
        """
        cache = self._caches.get(ticker)
        closes: deque[float] = (
            cache["closes"] if cache is not None else deque(maxlen=MAX_CLOSE_HISTORY)
        )

        rsi_14 = compute_rsi(closes, RSI_PERIOD)
        sma_50 = compute_sma(closes, SMA_SHORT_PERIOD)
        sma_200 = compute_sma(closes, SMA_LONG_PERIOD)

        sma_crossover = False
        if sma_50 is not None and sma_200 is not None:
            sma_crossover = sma_50 > sma_200

        return {
            "rsi_14": rsi_14,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "sma_crossover": sma_crossover,
        }

    # -- WebSocket lifecycle ------------------------------------------------

    async def start_ws(self, tickers: list[str]) -> None:
        """Connect to WebSocket, authenticate, subscribe, and stream.

        Launches a background asyncio.Task that reads messages and
        updates internal caches. Reconnects on disconnect.
        """
        if self._running:
            logger.warning("WebSocket already running — ignoring start_ws call")
            return

        self._tickers = list(tickers)
        self._running = True

        # Initialize caches for all tickers
        for ticker in self._tickers:
            self._ensure_cache(ticker)

        self._ws_task = asyncio.create_task(
            self._ws_loop(), name="massive-ws-loop"
        )
        logger.info("MassiveClient WebSocket task started for %s", self._tickers)

    async def stop_ws(self) -> None:
        """Gracefully shut down the WebSocket connection and task."""
        self._running = False

        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                logger.debug("Error closing WebSocket", exc_info=True)
            self._ws = None

        if self._ws_task is not None:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
            self._ws_task = None

        logger.info("MassiveClient WebSocket stopped")

    # -- WebSocket internals ------------------------------------------------

    async def _ws_loop(self) -> None:
        """Main WebSocket loop with auto-reconnect."""
        while self._running:
            try:
                await self._connect_and_stream()
            except asyncio.CancelledError:
                logger.debug("WebSocket loop cancelled")
                return
            except Exception:
                logger.exception("WebSocket connection error — reconnecting")

            if self._running:
                logger.info(
                    "Reconnecting in %.1f seconds...", RECONNECT_DELAY_SECONDS
                )
                await asyncio.sleep(RECONNECT_DELAY_SECONDS)

    async def _connect_and_stream(self) -> None:
        """Single WebSocket session: connect, auth, subscribe, read."""
        logger.info("Connecting to %s", WS_URL)

        async with websockets.connect(WS_URL) as ws:
            self._ws = ws

            # Wait for welcome message
            welcome = await ws.recv()
            logger.debug("WS welcome: %s", welcome)

            # Authenticate
            auth_msg = json.dumps({"action": "auth", "params": self._api_key})
            await ws.send(auth_msg)

            auth_resp = await ws.recv()
            self._validate_auth_response(auth_resp)
            logger.info("WebSocket authenticated successfully")

            # Subscribe to channels for all tickers
            await self._subscribe(ws)

            # Read messages until disconnect
            async for raw_msg in ws:
                if not self._running:
                    break
                self._process_message(raw_msg)

        self._ws = None

    def _validate_auth_response(self, raw: str | bytes) -> None:
        """Validate the authentication response from the server."""
        try:
            messages = json.loads(raw)
            if not isinstance(messages, list):
                messages = [messages]

            for msg in messages:
                status = msg.get("status")
                if status == "auth_failed":
                    raise ConnectionError(
                        f"WebSocket authentication failed: {msg.get('message', 'unknown')}"
                    )
                if status == "auth_success":
                    return

            logger.warning("Unexpected auth response: %s", raw)
        except json.JSONDecodeError:
            logger.warning("Non-JSON auth response: %s", raw)

    async def _subscribe(self, ws: ClientConnection) -> None:
        """Subscribe to trade, quote, and minute aggregate channels."""
        channels: list[str] = []
        for ticker in self._tickers:
            channels.extend([
                f"T.{ticker}",
                f"Q.{ticker}",
                f"AM.{ticker}",
            ])

        params = ",".join(channels)
        sub_msg = json.dumps({"action": "subscribe", "params": params})
        await ws.send(sub_msg)
        logger.info("Subscribed to channels: %s", params)

    def _process_message(self, raw: str | bytes) -> None:
        """Parse and route incoming WebSocket messages to cache handlers."""
        try:
            messages = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Malformed WebSocket message: %s", raw)
            return

        if not isinstance(messages, list):
            messages = [messages]

        for msg in messages:
            ev = msg.get("ev")
            if ev == "T":
                self._handle_trade(msg)
            elif ev == "Q":
                self._handle_quote(msg)
            elif ev == "AM":
                self._handle_minute_aggregate(msg)
            elif ev == "status":
                logger.debug("Status message: %s", msg.get("message", ""))
            else:
                logger.debug("Unhandled event type: %s", ev)

    def _handle_trade(self, msg: dict) -> None:
        """Cache latest trade and track pre-market trades."""
        ticker = msg.get("sym", "")
        if not ticker:
            return

        cache = self._ensure_cache(ticker)

        trade_data = {
            "price": msg.get("p", 0.0),
            "size": msg.get("s", 0),
            "timestamp": _unix_ms_to_iso(msg.get("t", 0)),
            "exchange": msg.get("x"),
            "conditions": msg.get("c", []),
        }

        cache["latest_trade"] = trade_data

        # Track pre-market trades (before 9:30 ET)
        ts_ms = msg.get("t", 0)
        if _is_premarket(ts_ms):
            cache["premarket_trades"].append(trade_data)

    def _handle_quote(self, msg: dict) -> None:
        """Cache latest NBBO quote."""
        ticker = msg.get("sym", "")
        if not ticker:
            return

        cache = self._ensure_cache(ticker)

        bid = msg.get("bp", 0.0)
        ask = msg.get("ap", 0.0)
        mid = (bid + ask) / 2.0 if bid > 0 and ask > 0 else 0.0

        cache["latest_quote"] = {
            "bid": bid,
            "bid_size": msg.get("bs", 0),
            "ask": ask,
            "ask_size": msg.get("as", 0),
            "mid": mid,
            "timestamp": _unix_ms_to_iso(msg.get("t", 0)),
        }

    def _handle_minute_aggregate(self, msg: dict) -> None:
        """Cache minute aggregate close for rolling indicator windows.

        Also updates previous_close when a new trading day begins
        (first aggregate resets pre-market tracking).
        """
        ticker = msg.get("sym", "")
        if not ticker:
            return

        cache = self._ensure_cache(ticker)
        close = msg.get("c")

        if close is not None:
            closes: deque[float] = cache["closes"]

            # If we have closes from before and it looks like a new day,
            # set previous_close from the last known close and reset
            # premarket tracking
            if closes and _is_new_trading_day(msg.get("s", 0), cache):
                cache["previous_close"] = closes[-1]
                cache["premarket_trades"] = deque(maxlen=500)

            closes.append(float(close))

    # -- REST (news only) ---------------------------------------------------

    async def get_recent_news(
        self, ticker: str, limit: int = 5
    ) -> list[dict]:
        """Fetch recent news articles for a ticker via REST API.

        Called sparingly — once per strategic review cycle.
        Returns list of dicts with: title, summary, published_utc.
        """
        url = (
            f"{NEWS_API_URL}"
            f"?ticker={ticker}"
            f"&limit={limit}"
            f"&apiKey={self._api_key}"
        )

        loop = asyncio.get_running_loop()

        try:
            raw_response: bytes = await loop.run_in_executor(
                None,
                lambda: urllib.request.urlopen(
                    url, timeout=REQUEST_TIMEOUT_SECONDS
                ).read(),
            )
            data = json.loads(raw_response)
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
            logger.warning("News API request failed for %s: %s", ticker, exc)
            return []

        results = data.get("results", [])
        if not isinstance(results, list):
            logger.warning("Unexpected news response format for %s", ticker)
            return []

        articles: list[dict] = []
        for article in results:
            articles.append({
                "title": article.get("title", ""),
                "summary": article.get("description", ""),
                "published_utc": article.get("published_utc", ""),
            })

        return articles


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def _unix_ms_to_iso(ts_ms: int) -> str:
    """Convert Unix millisecond timestamp to ISO 8601 string."""
    if ts_ms == 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
        return dt.isoformat()
    except (OSError, ValueError, OverflowError):
        return ""


def _is_premarket(ts_ms: int) -> bool:
    """Check if a Unix ms timestamp falls in pre-market hours (4:00-9:30 ET).

    Pre-market in UTC: 09:00 - 13:30 (EST) or 08:00 - 13:30 (EDT).
    Uses a conservative window of 08:00 - 14:30 UTC to cover both.
    """
    if ts_ms == 0:
        return False

    try:
        dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
        hour_utc = dt.hour
        minute_utc = dt.minute
        total_minutes = hour_utc * 60 + minute_utc
        # 08:00 UTC = 480 minutes, 14:30 UTC = 870 minutes
        return 480 <= total_minutes < 870
    except (OSError, ValueError, OverflowError):
        return False


def _is_new_trading_day(start_ts_ms: int, cache: dict) -> bool:
    """Heuristic: detect if a minute aggregate starts a new trading day.

    Compares the date of the aggregate start timestamp against the date
    of the last cached close (tracked via a _last_agg_date key).
    """
    if start_ts_ms == 0:
        return False

    try:
        dt = datetime.fromtimestamp(start_ts_ms / 1000.0, tz=timezone.utc)
        current_date = dt.date()
    except (OSError, ValueError, OverflowError):
        return False

    last_date = cache.get("_last_agg_date")
    cache["_last_agg_date"] = current_date

    if last_date is None:
        return False

    return current_date != last_date
