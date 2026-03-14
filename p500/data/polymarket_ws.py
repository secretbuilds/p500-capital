"""PolymarketWSClient: live orderbook prices from Polymarket CLOB.

Connects to the public Polymarket WebSocket endpoint for orderbook data.
No authentication required for reading prices. Caches latest bid/ask per
market (condition_id) and provides convenience methods for best bid,
best ask, mid price, and depth.

Protocol: wss://ws-subscriptions-clob.polymarket.com/ws/market
Subscribe: {"type": "subscribe", "channel": "market", "markets": [condition_id]}
Book update: {"event_type": "book", "market": "...", "bids": [...], "asks": [...]}
Each bid/ask: {"price": "0.55", "size": "100.0"}
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Final

import websockets
from websockets.asyncio.client import ClientConnection

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WS_URL: Final[str] = "wss://ws-subscriptions-clob.polymarket.com/ws/market"




# ---------------------------------------------------------------------------
# PolymarketWSClient
# ---------------------------------------------------------------------------


class PolymarketWSClient:
    """Live orderbook prices from Polymarket CLOB WebSocket.

    Public data -- no authentication needed. Subscribes to market channels
    and caches the latest orderbook snapshot per condition_id.
    """

    def __init__(self) -> None:
        self._ws: ClientConnection | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._connected: bool = False

        # {condition_id: {"bids": [...], "asks": [...], "last_update": datetime}}
        self._orderbooks: dict[str, dict] = {}

        # Ticker mapping: (ticker, contract_type) -> condition_id
        self._ticker_map: dict[tuple[str, str], str] = {}

        # Global last update time (for WSClientProtocol compatibility)
        self._last_update: datetime | None = None

    # -- WSClientProtocol interface -----------------------------------------

    @property
    def last_update_time(self) -> datetime | None:
        """Timestamp of the most recent orderbook update across all markets."""
        return self._last_update

    async def connect(self) -> None:
        """Establish WebSocket connection and start background reader.

        This is a long-lived coroutine: it connects, then reads messages
        until the connection drops or disconnect() is called.
        """
        logger.info("Connecting to Polymarket WS at %s", WS_URL)
        ws = await websockets.connect(WS_URL)
        self._ws = ws
        self._connected = True
        logger.info("Polymarket WS connected")

        try:
            async for raw_msg in ws:
                if not self._connected:
                    break
                self._process_raw_message(raw_msg)
        except websockets.exceptions.ConnectionClosed:
            logger.info("Polymarket WS connection closed")
        finally:
            self._connected = False
            self._ws = None

    async def disconnect(self) -> None:
        """Gracefully close the WebSocket connection."""
        self._connected = False

        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                logger.debug("Error closing Polymarket WS", exc_info=True)
            self._ws = None

        if self._read_task is not None:
            self._read_task.cancel()
            try:
                await self._read_task
            except asyncio.CancelledError:
                pass
            self._read_task = None

        logger.info("Polymarket WS disconnected")

    def is_connected(self) -> bool:
        """Whether the WebSocket connection is currently active."""
        return self._connected

    # -- Subscriptions ------------------------------------------------------

    async def subscribe_market(self, condition_id: str) -> None:
        """Subscribe to orderbook updates for a specific market.

        Sends a subscribe message over the active WebSocket connection.
        Raises ConnectionError if not connected.
        """
        if self._ws is None or not self._connected:
            raise ConnectionError(
                "Cannot subscribe: not connected to Polymarket WS"
            )

        msg = self._build_subscribe_message(condition_id)
        await self._ws.send(json.dumps(msg))
        logger.info("Subscribed to Polymarket market %s", condition_id)

    def _build_subscribe_message(self, condition_id: str) -> dict:
        """Build the subscribe JSON message for a market channel."""
        return {
            "type": "subscribe",
            "channel": "market",
            "markets": [condition_id],
        }

    # -- Orderbook queries --------------------------------------------------

    def get_best_bid(self, condition_id: str) -> float | None:
        """Highest bid price from cached orderbook, or None."""
        book = self._orderbooks.get(condition_id)
        if book is None:
            return None

        bids: list[dict] = book.get("bids", [])
        if not bids:
            return None

        return max(float(entry["price"]) for entry in bids)

    def get_best_ask(self, condition_id: str) -> float | None:
        """Lowest ask price from cached orderbook, or None."""
        book = self._orderbooks.get(condition_id)
        if book is None:
            return None

        asks: list[dict] = book.get("asks", [])
        if not asks:
            return None

        return min(float(entry["price"]) for entry in asks)

    def get_mid_price(self, condition_id: str) -> float | None:
        """Mid price: (best_bid + best_ask) / 2, or None if either is missing."""
        best_bid = self.get_best_bid(condition_id)
        best_ask = self.get_best_ask(condition_id)

        if best_bid is None or best_ask is None:
            return None

        return (best_bid + best_ask) / 2.0

    def get_depth(
        self, condition_id: str, within_cents: int = 3
    ) -> float | None:
        """Total size of orders within N cents of mid price.

        Sums the size of all bids and asks whose price is within
        `within_cents` / 100 of the mid price. Returns None if
        mid price cannot be computed.
        """
        mid = self.get_mid_price(condition_id)
        if mid is None:
            return None

        # Small epsilon for floating-point comparison at cent boundaries
        epsilon = 1e-9
        threshold = within_cents / 100.0 + epsilon
        book = self._orderbooks[condition_id]
        total = 0.0

        for entry in book.get("bids", []):
            price = float(entry["price"])
            if abs(price - mid) <= threshold:
                total += float(entry["size"])

        for entry in book.get("asks", []):
            price = float(entry["price"])
            if abs(price - mid) <= threshold:
                total += float(entry["size"])

        return total

    # -- Ticker mapping convenience -----------------------------------------

    def set_market_mapping(
        self, ticker: str, contract_type: str, condition_id: str
    ) -> None:
        """Map a (ticker, contract_type) pair to a Polymarket condition_id."""
        self._ticker_map = {
            **self._ticker_map,
            (ticker, contract_type): condition_id,
        }

    def get_price_for_ticker(
        self, ticker: str, contract_type: str
    ) -> float | None:
        """Look up condition_id for a ticker and return its mid price."""
        condition_id = self._ticker_map.get((ticker, contract_type))
        if condition_id is None:
            return None

        return self.get_mid_price(condition_id)

    # -- Message processing -------------------------------------------------

    def _process_raw_message(self, raw: str | bytes) -> None:
        """Parse a raw WebSocket message and route to handlers."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Malformed Polymarket WS message: %s", raw)
            return

        # Handle both single messages and arrays
        messages = data if isinstance(data, list) else [data]

        for msg in messages:
            event_type = msg.get("event_type", "")
            if event_type == "book":
                self._process_book_message(msg)
            else:
                logger.debug("Unhandled Polymarket event: %s", event_type)

    def _process_book_message(self, msg: dict) -> None:
        """Process an orderbook snapshot message.

        Replaces the full cached orderbook for the given market.
        """
        market = msg.get("market", "")
        if not market:
            logger.warning("Book message missing 'market' field")
            return

        now = datetime.now(tz=timezone.utc)

        bids = msg.get("bids", [])
        asks = msg.get("asks", [])

        self._orderbooks = {
            **self._orderbooks,
            market: {
                "bids": list(bids),
                "asks": list(asks),
                "last_update": now,
            },
        }

        self._last_update = now
