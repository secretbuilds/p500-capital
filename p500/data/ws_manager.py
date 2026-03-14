"""WSManager: lifecycle for all WS connections.

Manages the lifecycle of WebSocket connections (Synth, Polymarket, Massive)
with auto-reconnect, exponential backoff, and health tracking.
Each connection runs in its own asyncio.Task.

The actual WS client classes are implemented separately. This manager
only manages their lifecycle via the WSClientProtocol interface.
"""

from __future__ import annotations

import asyncio
import enum
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from p500.messages import SystemEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_INITIAL_BACKOFF_SECONDS: float = 1.0
_MAX_BACKOFF_SECONDS: float = 60.0
_BACKOFF_MULTIPLIER: float = 2.0
_STALE_THRESHOLD_SECONDS: int = 7200  # 2 hours


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class WSClientProtocol(Protocol):
    """Interface that WS client classes must implement."""

    last_update_time: datetime | None

    async def connect(self) -> None: ...

    async def disconnect(self) -> None: ...

    def is_connected(self) -> bool: ...


# ---------------------------------------------------------------------------
# Connection state
# ---------------------------------------------------------------------------


class ConnectionState(enum.Enum):
    """State of a single WebSocket connection."""

    DISCONNECTED = "disconnected"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"


# ---------------------------------------------------------------------------
# Client descriptor
# ---------------------------------------------------------------------------

_CLIENT_NAMES: tuple[str, ...] = ("synth", "polymarket", "massive")


# ---------------------------------------------------------------------------
# WSManager
# ---------------------------------------------------------------------------


class WSManager:
    """Manages lifecycle of all WebSocket connections.

    Each connection runs in its own asyncio.Task with auto-reconnect
    and exponential backoff on failure.
    """

    def __init__(
        self,
        synth_client: WSClientProtocol,
        polymarket_client: WSClientProtocol,
        massive_client: WSClientProtocol,
    ) -> None:
        self._clients: dict[str, WSClientProtocol] = {
            "synth": synth_client,
            "polymarket": polymarket_client,
            "massive": massive_client,
        }
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._states: dict[str, ConnectionState] = {
            name: ConnectionState.DISCONNECTED for name in _CLIENT_NAMES
        }
        self._backoffs: dict[str, float] = {
            name: _INITIAL_BACKOFF_SECONDS for name in _CLIENT_NAMES
        }
        self._running: bool = False

        # Optional event callback — set externally to receive SystemEvents.
        self.on_event: Callable[[SystemEvent], None] | None = None

        # Injectable sleep function for testability (avoids patching asyncio.sleep).
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    # -- Client access properties -------------------------------------------

    @property
    def synth(self) -> WSClientProtocol:
        return self._clients["synth"]

    @property
    def polymarket(self) -> WSClientProtocol:
        return self._clients["polymarket"]

    @property
    def massive(self) -> WSClientProtocol:
        return self._clients["massive"]

    # -- Lifecycle ----------------------------------------------------------

    async def start(self) -> None:
        """Start all clients in parallel asyncio.Tasks.

        Idempotent: calling start() when already running is a no-op.
        """
        if self._running:
            logger.warning("WSManager already running — ignoring start()")
            return

        self._running = True

        for name in _CLIENT_NAMES:
            task = asyncio.create_task(
                self._connection_loop(name),
                name=f"ws-{name}",
            )
            self._tasks[name] = task

        logger.info("WSManager started all connection tasks")

    async def stop(self) -> None:
        """Gracefully shut down all clients and cancel tasks."""
        self._running = False

        # Cancel all tasks first
        for name, task in self._tasks.items():
            if not task.done():
                task.cancel()

        # Wait for all tasks to finish
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

        # Disconnect all clients
        for name, client in self._clients.items():
            try:
                await client.disconnect()
            except Exception:
                logger.debug("Error disconnecting %s", name, exc_info=True)

        # Reset state
        for name in _CLIENT_NAMES:
            self._states[name] = ConnectionState.DISCONNECTED
            self._backoffs[name] = _INITIAL_BACKOFF_SECONDS

        self._tasks.clear()
        logger.info("WSManager stopped all connections")

    # -- Health -------------------------------------------------------------

    def health(self) -> dict[str, str]:
        """Return status per connection.

        Returns a dict like:
            {"synth": "connected", "polymarket": "disconnected", "massive": "reconnecting"}
        """
        result: dict[str, str] = {}
        for name in _CLIENT_NAMES:
            state = self._states.get(name, ConnectionState.DISCONNECTED)
            if state == ConnectionState.RECONNECTING:
                result[name] = "reconnecting"
            elif self._clients[name].is_connected():
                result[name] = "connected"
            else:
                result[name] = "disconnected"
        return result

    # -- Stale data tracking ------------------------------------------------

    def stale_clients(self) -> dict[str, datetime]:
        """Return clients whose last_update_time exceeds the stale threshold.

        Returns a dict of {client_name: last_update_time} for stale clients.
        Clients with no last_update_time are not considered stale.
        """
        now = datetime.now(tz=timezone.utc)
        stale: dict[str, datetime] = {}

        for name, client in self._clients.items():
            last_update = client.last_update_time
            if last_update is None:
                continue
            elapsed = (now - last_update).total_seconds()
            if elapsed > _STALE_THRESHOLD_SECONDS:
                stale[name] = last_update

        return stale

    # -- Internal connection loop -------------------------------------------

    async def _connection_loop(self, name: str) -> None:
        """Run the connect/reconnect loop for a single client.

        Expects connect() to be a long-lived coroutine that blocks while
        the connection is alive (e.g., an internal read loop). When connect()
        returns normally, the connection ended gracefully. When it raises,
        the connection failed.

        On failure, waits with exponential backoff before retrying.
        On success, resets the backoff delay.
        """
        client = self._clients[name]

        while self._running:
            try:
                self._states[name] = ConnectionState.RECONNECTING
                self._emit_event("ws_reconnecting", name)

                await client.connect()

                # connect() returned normally — connection was alive then ended.
                self._states[name] = ConnectionState.CONNECTED
                self._backoffs[name] = _INITIAL_BACKOFF_SECONDS
                self._emit_event("ws_connected", name)

                # Graceful disconnect — will reconnect on next loop iteration.
                self._states[name] = ConnectionState.DISCONNECTED
                self._emit_event("ws_disconnected", name)

            except asyncio.CancelledError:
                logger.debug("Connection loop for %s cancelled", name)
                return

            except Exception:
                logger.exception(
                    "Connection error for %s — retrying with backoff", name
                )
                self._states[name] = ConnectionState.DISCONNECTED
                self._emit_event("ws_disconnected", name)

                if not self._running:
                    break

                delay = self._backoffs[name]
                logger.info(
                    "Reconnecting %s in %.1fs (backoff)", name, delay
                )
                try:
                    await self._sleep(delay)
                except asyncio.CancelledError:
                    return

                # Exponential backoff with cap
                self._backoffs[name] = min(
                    delay * _BACKOFF_MULTIPLIER,
                    _MAX_BACKOFF_SECONDS,
                )

    # -- Event emission -----------------------------------------------------

    def _emit_event(self, event_type: str, client_name: str) -> None:
        """Emit a SystemEvent if an event callback is registered."""
        if self.on_event is None:
            return

        event = SystemEvent(
            event_type=event_type,
            payload={"client": client_name},
            timestamp=datetime.now(tz=timezone.utc),
        )
        try:
            self.on_event(event)
        except Exception:
            logger.debug(
                "Error in on_event callback for %s/%s",
                event_type,
                client_name,
                exc_info=True,
            )
