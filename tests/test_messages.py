"""Tests for frozen message types."""

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from p500.messages import (
    DirectorCommand,
    DirectorReport,
    HeartbeatPing,
    HeartbeatPong,
    HumanDirective,
    SystemEvent,
    TraderReport,
)

NOW = datetime.now(tz=timezone.utc)


# -- Instantiation ----------------------------------------------------------


class TestInstantiation:
    """Every message type can be created with valid data."""

    def test_human_directive(self) -> None:
        msg = HumanDirective(text="increase exposure", timestamp=NOW)
        assert msg.text == "increase exposure"
        assert msg.timestamp == NOW

    def test_director_command(self) -> None:
        msg = DirectorCommand(
            command="spawn",
            payload={"market": "BTC-USD"},
            timestamp=NOW,
        )
        assert msg.command == "spawn"
        assert msg.payload == {"market": "BTC-USD"}

    def test_trader_report(self) -> None:
        msg = TraderReport(
            trader_id="t-001",
            report_type="trade_executed",
            details={"price": 100.5},
            timestamp=NOW,
        )
        assert msg.trader_id == "t-001"
        assert msg.report_type == "trade_executed"
        assert msg.details == {"price": 100.5}

    def test_director_report(self) -> None:
        actions = ({"action": "spawned", "trader_id": "t-002"},)
        msg = DirectorReport(
            summary="All systems nominal",
            actions=actions,
            timestamp=NOW,
        )
        assert msg.summary == "All systems nominal"
        assert msg.actions == actions

    def test_system_event(self) -> None:
        msg = SystemEvent(
            event_type="startup",
            payload={"version": "0.1.0"},
            timestamp=NOW,
        )
        assert msg.event_type == "startup"

    def test_heartbeat_ping(self) -> None:
        msg = HeartbeatPing(source="director", timestamp=NOW)
        assert msg.source == "director"

    def test_heartbeat_pong(self) -> None:
        msg = HeartbeatPong(source="trader-01", status="healthy", timestamp=NOW)
        assert msg.source == "trader-01"
        assert msg.status == "healthy"


# -- Immutability ------------------------------------------------------------


_ALL_MESSAGES = [
    HumanDirective(text="x", timestamp=NOW),
    DirectorCommand(command="spawn", payload={}, timestamp=NOW),
    TraderReport(
        trader_id="t", report_type="heartbeat", details={}, timestamp=NOW
    ),
    DirectorReport(summary="s", actions=(), timestamp=NOW),
    SystemEvent(event_type="e", payload={}, timestamp=NOW),
    HeartbeatPing(source="src", timestamp=NOW),
    HeartbeatPong(source="src", status="ok", timestamp=NOW),
]


class TestImmutability:
    """Frozen dataclasses reject attribute assignment."""

    @pytest.mark.parametrize("msg", _ALL_MESSAGES, ids=lambda m: type(m).__name__)
    def test_cannot_set_timestamp(self, msg: object) -> None:
        with pytest.raises(FrozenInstanceError):
            msg.timestamp = NOW  # type: ignore[misc]

    def test_cannot_set_text(self) -> None:
        msg = HumanDirective(text="original", timestamp=NOW)
        with pytest.raises(FrozenInstanceError):
            msg.text = "changed"  # type: ignore[misc]

    def test_cannot_set_command(self) -> None:
        msg = DirectorCommand(command="spawn", payload={}, timestamp=NOW)
        with pytest.raises(FrozenInstanceError):
            msg.command = "kill"  # type: ignore[misc]

    def test_cannot_set_trader_id(self) -> None:
        msg = TraderReport(
            trader_id="t", report_type="heartbeat", details={}, timestamp=NOW
        )
        with pytest.raises(FrozenInstanceError):
            msg.trader_id = "other"  # type: ignore[misc]

    def test_cannot_set_summary(self) -> None:
        msg = DirectorReport(summary="s", actions=(), timestamp=NOW)
        with pytest.raises(FrozenInstanceError):
            msg.summary = "new"  # type: ignore[misc]

    def test_cannot_set_source(self) -> None:
        msg = HeartbeatPing(source="a", timestamp=NOW)
        with pytest.raises(FrozenInstanceError):
            msg.source = "b"  # type: ignore[misc]

    def test_cannot_set_status(self) -> None:
        msg = HeartbeatPong(source="a", status="ok", timestamp=NOW)
        with pytest.raises(FrozenInstanceError):
            msg.status = "dead"  # type: ignore[misc]
