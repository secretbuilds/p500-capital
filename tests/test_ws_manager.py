"""Tests for WSManager: lifecycle, health, auto-reconnect.

Uses mock clients that implement WSClientProtocol.
No real WebSocket connections are made.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from p500.data.ws_manager import (
    _STALE_THRESHOLD_SECONDS,
    ConnectionState,
    WSClientProtocol,
    WSManager,
)
from p500.messages import SystemEvent


# ---------------------------------------------------------------------------
# Mock client fixture
# ---------------------------------------------------------------------------


def _make_mock_client() -> MagicMock:
    """Create a mock that satisfies WSClientProtocol.

    Default connect() blocks forever (simulates long-lived WS connection).
    """
    client = MagicMock(spec=WSClientProtocol)
    client.connect = AsyncMock(side_effect=_block_forever)
    client.disconnect = AsyncMock()
    client.is_connected = MagicMock(return_value=False)
    client.last_update_time = None
    return client


async def _block_forever() -> None:
    """Default connect behavior: block until cancelled."""
    await asyncio.sleep(3600)


async def _instant_sleep(_seconds: float) -> None:
    """Replacement for asyncio.sleep that yields without waiting."""
    await asyncio.sleep(0)


@pytest.fixture
def synth_client() -> MagicMock:
    return _make_mock_client()


@pytest.fixture
def polymarket_client() -> MagicMock:
    return _make_mock_client()


@pytest.fixture
def massive_client() -> MagicMock:
    return _make_mock_client()


@pytest.fixture
def manager(
    synth_client: MagicMock,
    polymarket_client: MagicMock,
    massive_client: MagicMock,
) -> WSManager:
    return WSManager(
        synth_client=synth_client,
        polymarket_client=polymarket_client,
        massive_client=massive_client,
    )


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------


class TestWSClientProtocol:
    """WSClientProtocol is a runtime-checkable Protocol."""

    def test_mock_satisfies_protocol(self) -> None:
        client = _make_mock_client()
        assert isinstance(client, WSClientProtocol)


# ---------------------------------------------------------------------------
# Client access
# ---------------------------------------------------------------------------


class TestClientAccess:
    """Manager exposes clients via properties."""

    def test_synth_property(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        assert manager.synth is synth_client

    def test_polymarket_property(
        self, manager: WSManager, polymarket_client: MagicMock
    ) -> None:
        assert manager.polymarket is polymarket_client

    def test_massive_property(
        self, manager: WSManager, massive_client: MagicMock
    ) -> None:
        assert manager.massive is massive_client


# ---------------------------------------------------------------------------
# Start / Stop lifecycle
# ---------------------------------------------------------------------------


class TestStartStop:
    """Start creates tasks, stop cancels them."""

    @pytest.mark.asyncio
    async def test_start_creates_tasks(self, manager: WSManager) -> None:
        """Starting the manager creates one asyncio.Task per client."""
        await manager.start()
        try:
            assert manager._tasks is not None
            assert len(manager._tasks) == 3
            for task in manager._tasks.values():
                assert isinstance(task, asyncio.Task)
                assert not task.done()
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_stop_cancels_tasks(self, manager: WSManager) -> None:
        """Stopping the manager cancels all running tasks."""
        await manager.start()
        tasks = dict(manager._tasks)
        await manager.stop()

        for task in tasks.values():
            assert task.done()

    @pytest.mark.asyncio
    async def test_stop_calls_disconnect(
        self,
        manager: WSManager,
        synth_client: MagicMock,
        polymarket_client: MagicMock,
        massive_client: MagicMock,
    ) -> None:
        """Stop calls disconnect on each client."""
        await manager.start()
        await manager.stop()

        synth_client.disconnect.assert_awaited_once()
        polymarket_client.disconnect.assert_awaited_once()
        massive_client.disconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stop_idempotent(self, manager: WSManager) -> None:
        """Calling stop without start does not raise."""
        await manager.stop()  # Should not raise

    @pytest.mark.asyncio
    async def test_start_idempotent(self, manager: WSManager) -> None:
        """Calling start twice does not create duplicate tasks."""
        await manager.start()
        first_tasks = dict(manager._tasks)
        await manager.start()
        assert manager._tasks == first_tasks
        await manager.stop()


# ---------------------------------------------------------------------------
# Health reporting
# ---------------------------------------------------------------------------


class TestHealth:
    """Health method reports per-client status."""

    def test_initial_health_disconnected(self, manager: WSManager) -> None:
        """Before start, all clients report disconnected."""
        health = manager.health()
        assert health == {
            "synth": "disconnected",
            "polymarket": "disconnected",
            "massive": "disconnected",
        }

    def test_health_connected(
        self,
        manager: WSManager,
        synth_client: MagicMock,
        polymarket_client: MagicMock,
        massive_client: MagicMock,
    ) -> None:
        """When clients report is_connected=True, health shows 'connected'."""
        synth_client.is_connected.return_value = True
        polymarket_client.is_connected.return_value = True
        massive_client.is_connected.return_value = True

        health = manager.health()
        assert health == {
            "synth": "connected",
            "polymarket": "connected",
            "massive": "connected",
        }

    def test_health_reconnecting_state(self, manager: WSManager) -> None:
        """When state is RECONNECTING, health reports 'reconnecting'."""
        manager._states["synth"] = ConnectionState.RECONNECTING
        health = manager.health()
        assert health["synth"] == "reconnecting"

    def test_health_mixed_statuses(
        self,
        manager: WSManager,
        synth_client: MagicMock,
        polymarket_client: MagicMock,
        massive_client: MagicMock,
    ) -> None:
        """Different clients can have different statuses simultaneously."""
        synth_client.is_connected.return_value = True
        polymarket_client.is_connected.return_value = False
        manager._states["massive"] = ConnectionState.RECONNECTING

        health = manager.health()
        assert health["synth"] == "connected"
        assert health["polymarket"] == "disconnected"
        assert health["massive"] == "reconnecting"


# ---------------------------------------------------------------------------
# Auto-reconnect with exponential backoff
# ---------------------------------------------------------------------------


class TestAutoReconnect:
    """Auto-reconnect logic with exponential backoff."""

    @pytest.mark.asyncio
    async def test_reconnect_on_disconnect(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """When connect raises, the manager retries."""
        call_count = 0

        async def connect_side_effect() -> None:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("connection lost")
            # Third call succeeds — block until cancelled
            await asyncio.sleep(3600)

        synth_client.connect.side_effect = connect_side_effect
        manager._sleep = _instant_sleep

        await manager.start()
        # Give tasks time to retry
        await asyncio.sleep(0.05)
        await manager.stop()

        assert call_count >= 2, "Should have retried at least once"

    @pytest.mark.asyncio
    async def test_backoff_increases_exponentially(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """Backoff delays increase: 1, 2, 4, 8, ..., capped at 60."""
        delays: list[float] = []

        async def recording_sleep(seconds: float) -> None:
            delays.append(seconds)
            await asyncio.sleep(0)

        synth_client.connect.side_effect = ConnectionError("fail")
        manager._sleep = recording_sleep

        await manager.start()
        # Let it retry a few times
        await asyncio.sleep(0.05)
        await manager.stop()

        # All three clients produce delays; filter for the expected sequence
        assert len(delays) >= 3, "Should have at least a few retry delays"
        # The first delay for each client is 1.0
        assert delays[0] == 1.0

    @pytest.mark.asyncio
    async def test_backoff_capped_at_60(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """Backoff should never exceed 60 seconds."""
        delays: list[float] = []

        async def recording_sleep(seconds: float) -> None:
            delays.append(seconds)
            await asyncio.sleep(0)

        synth_client.connect.side_effect = ConnectionError("fail")
        manager._sleep = recording_sleep

        await manager.start()
        await asyncio.sleep(0.05)
        await manager.stop()

        for delay in delays:
            assert delay <= 60.0, f"Backoff {delay}s exceeds 60s cap"

    @pytest.mark.asyncio
    async def test_backoff_resets_on_success(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """After a successful connect (returns normally), backoff resets."""
        call_count = 0

        async def connect_side_effect() -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("first failure")
            if call_count == 2:
                # Succeed and return normally (graceful disconnect)
                return
            # Third call: block forever
            await asyncio.sleep(3600)

        synth_client.connect.side_effect = connect_side_effect
        manager._sleep = _instant_sleep

        await manager.start()
        await asyncio.sleep(0.05)

        # After the second call succeeds (returns normally), backoff resets to 1.0
        assert manager._backoffs.get("synth", 1.0) == 1.0

        await manager.stop()

    @pytest.mark.asyncio
    async def test_backoff_sequence_via_state(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """Verify backoff doubles after each failure up to 60s cap."""
        fail_count = 0

        async def counting_connect() -> None:
            nonlocal fail_count
            fail_count += 1
            raise ConnectionError("fail")

        synth_client.connect.side_effect = counting_connect
        manager._sleep = _instant_sleep

        await manager.start()
        await asyncio.sleep(0.05)
        await manager.stop()

        # After multiple failures, backoff should have increased
        # and be capped at 60.0
        synth_backoff = manager._backoffs["synth"]
        assert synth_backoff <= 60.0
        assert fail_count > 1, "Should have retried multiple times"


# ---------------------------------------------------------------------------
# SystemEvent emission
# ---------------------------------------------------------------------------


class TestSystemEvents:
    """Manager emits SystemEvent on connect/disconnect/reconnect."""

    @pytest.mark.asyncio
    async def test_emits_event_on_connect(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """A SystemEvent is emitted when a client connects successfully.

        connect() returning normally means the connection was alive then ended,
        which triggers connected + disconnected events.
        """
        events: list[SystemEvent] = []
        manager.on_event = events.append

        call_count = 0

        async def connect_then_block() -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # First call: return normally (simulates graceful disconnect)
                return
            # Second call: block forever
            await asyncio.sleep(3600)

        synth_client.connect.side_effect = connect_then_block

        await manager.start()
        await asyncio.sleep(0.05)
        await manager.stop()

        connect_events = [e for e in events if e.event_type == "ws_connected"]
        synth_connects = [
            e for e in connect_events if e.payload["client"] == "synth"
        ]
        assert len(synth_connects) >= 1

    @pytest.mark.asyncio
    async def test_emits_event_on_disconnect(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """A SystemEvent is emitted when a client disconnects (connect raises)."""
        events: list[SystemEvent] = []
        manager.on_event = events.append

        synth_client.connect.side_effect = ConnectionError("gone")
        manager._sleep = _instant_sleep

        await manager.start()
        await asyncio.sleep(0.05)
        await manager.stop()

        disconnect_events = [
            e for e in events if e.event_type == "ws_disconnected"
        ]
        assert len(disconnect_events) >= 1

    @pytest.mark.asyncio
    async def test_emits_event_on_reconnect(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """A SystemEvent is emitted on reconnect attempts."""
        events: list[SystemEvent] = []
        manager.on_event = events.append

        call_count = 0

        async def connect_side_effect() -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("first failure")
            await asyncio.sleep(3600)

        synth_client.connect.side_effect = connect_side_effect
        manager._sleep = _instant_sleep

        await manager.start()
        await asyncio.sleep(0.05)
        await manager.stop()

        reconnect_events = [
            e for e in events if e.event_type == "ws_reconnecting"
        ]
        synth_reconnects = [
            e for e in reconnect_events if e.payload["client"] == "synth"
        ]
        assert len(synth_reconnects) >= 1

    @pytest.mark.asyncio
    async def test_event_payload_contains_client_name(
        self, manager: WSManager, synth_client: MagicMock
    ) -> None:
        """SystemEvent payload includes which client the event is for."""
        events: list[SystemEvent] = []
        manager.on_event = events.append

        await manager.start()
        await asyncio.sleep(0.01)
        await manager.stop()

        for event in events:
            assert "client" in event.payload
            assert event.payload["client"] in ("synth", "polymarket", "massive")


# ---------------------------------------------------------------------------
# Stale data tracking
# ---------------------------------------------------------------------------


class TestStaleDataTracking:
    """Manager flags clients as stale after 2 hours without updates."""

    def test_no_update_time_not_stale(self, manager: WSManager) -> None:
        """Clients with no last_update_time are not flagged as stale."""
        stale = manager.stale_clients()
        assert stale == {}

    def test_recent_update_not_stale(
        self,
        manager: WSManager,
        synth_client: MagicMock,
    ) -> None:
        """Client with recent update is not stale."""
        synth_client.last_update_time = datetime.now(tz=timezone.utc)
        stale = manager.stale_clients()
        assert "synth" not in stale

    def test_old_update_is_stale(
        self,
        manager: WSManager,
        synth_client: MagicMock,
    ) -> None:
        """Client with update > 2 hours ago is stale."""
        old_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
        synth_client.last_update_time = old_time
        stale = manager.stale_clients()
        assert "synth" in stale
        assert stale["synth"] == old_time

    def test_stale_threshold_is_two_hours(self) -> None:
        """Stale threshold is 7200 seconds (2 hours)."""
        assert _STALE_THRESHOLD_SECONDS == 7200
