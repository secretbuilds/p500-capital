"""Status lifecycle enums with validated transitions for system and traders."""

from __future__ import annotations

from enum import Enum, auto
from typing import FrozenSet, Mapping


# ---------------------------------------------------------------------------
# Custom exception
# ---------------------------------------------------------------------------


class IllegalTransition(Exception):
    """Raised when a status transition violates the lifecycle rules."""

    def __init__(self, current: Enum, target: Enum) -> None:
        self.current = current
        self.target = target
        super().__init__(
            f"Illegal transition: {current.name} -> {target.name}"
        )


# ---------------------------------------------------------------------------
# System lifecycle
# ---------------------------------------------------------------------------


class SystemStatus(Enum):
    """Top-level system status."""

    BOOTING = auto()
    RUNNING = auto()
    DEGRADED = auto()
    HALTED = auto()


_SYSTEM_TRANSITIONS: Mapping[SystemStatus, FrozenSet[SystemStatus]] = {
    SystemStatus.BOOTING: frozenset({SystemStatus.RUNNING}),
    SystemStatus.RUNNING: frozenset({SystemStatus.DEGRADED, SystemStatus.HALTED}),
    SystemStatus.DEGRADED: frozenset({SystemStatus.RUNNING, SystemStatus.HALTED}),
    SystemStatus.HALTED: frozenset({SystemStatus.BOOTING}),
}


def transition_system(
    current: SystemStatus, target: SystemStatus
) -> SystemStatus:
    """Validate and execute a system status transition.

    Returns *target* on success; raises ``IllegalTransition`` otherwise.
    """
    if target not in _SYSTEM_TRANSITIONS.get(current, frozenset()):
        raise IllegalTransition(current, target)
    return target


# ---------------------------------------------------------------------------
# Trader lifecycle
# ---------------------------------------------------------------------------


class TraderStatus(Enum):
    """Per-trader status."""

    STARTING = auto()
    ACTIVE = auto()
    PAUSED = auto()
    SHUTTING_DOWN = auto()
    KILLED = auto()


_TRADER_TRANSITIONS: Mapping[TraderStatus, FrozenSet[TraderStatus]] = {
    TraderStatus.STARTING: frozenset({TraderStatus.ACTIVE, TraderStatus.KILLED}),
    TraderStatus.ACTIVE: frozenset(
        {TraderStatus.PAUSED, TraderStatus.SHUTTING_DOWN, TraderStatus.KILLED}
    ),
    TraderStatus.PAUSED: frozenset(
        {TraderStatus.ACTIVE, TraderStatus.SHUTTING_DOWN, TraderStatus.KILLED}
    ),
    TraderStatus.SHUTTING_DOWN: frozenset({TraderStatus.KILLED}),
    TraderStatus.KILLED: frozenset(),  # terminal
}


def transition_trader(
    current: TraderStatus, target: TraderStatus
) -> TraderStatus:
    """Validate and execute a trader status transition.

    Returns *target* on success; raises ``IllegalTransition`` otherwise.
    """
    if target not in _TRADER_TRANSITIONS.get(current, frozenset()):
        raise IllegalTransition(current, target)
    return target
