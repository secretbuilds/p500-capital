"""Frozen message types for inter-component communication.

All messages are immutable dataclasses passed via asyncio.Queues.
Dict fields are wrapped in ``MappingProxyType`` at construction time
to enforce runtime immutability.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Literal


@dataclass(frozen=True)
class HumanDirective:
    """Board to Director — human-originated instruction."""

    text: str
    timestamp: datetime


@dataclass(frozen=True)
class DirectorCommand:
    """Director to TraderPool — operational command."""

    command: Literal[
        "spawn", "kill", "pause", "resume", "adjust", "allocate", "recall"
    ]
    payload: Mapping[str, Any]
    timestamp: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.payload, MappingProxyType):
            object.__setattr__(
                self, "payload", MappingProxyType(dict(self.payload))
            )


@dataclass(frozen=True)
class TraderReport:
    """Trader to Director — status or event report."""

    trader_id: str
    report_type: Literal[
        "trade_executed",
        "trade_skipped",
        "position_update",
        "cycle_complete",
        "error",
        "heartbeat",
    ]
    details: Mapping[str, Any]
    timestamp: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.details, MappingProxyType):
            object.__setattr__(
                self, "details", MappingProxyType(dict(self.details))
            )


@dataclass(frozen=True)
class DirectorReport:
    """Director to Board/TUI — aggregated summary."""

    summary: str
    # Using tuple for immutability (list alternative).
    actions: tuple[dict, ...]
    timestamp: datetime


@dataclass(frozen=True)
class SystemEvent:
    """Any component to TUI — generic system event."""

    event_type: str
    payload: Mapping[str, Any]
    timestamp: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.payload, MappingProxyType):
            object.__setattr__(
                self, "payload", MappingProxyType(dict(self.payload))
            )


@dataclass(frozen=True)
class HeartbeatPing:
    """Health-check request."""

    source: str
    timestamp: datetime


@dataclass(frozen=True)
class HeartbeatPong:
    """Health-check response."""

    source: str
    status: str
    timestamp: datetime
