"""CapitalState frozen dataclass."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType


@dataclass(frozen=True)
class CapitalState:
    """Immutable snapshot of capital allocation.

    All transitions produce a NEW instance — callers must never mutate
    the ``allocated`` or ``deployed`` dicts in-place.

    Dict fields are wrapped in ``MappingProxyType`` at construction time
    to enforce runtime immutability.
    """

    total_equity: float
    reserve: float
    allocated: Mapping[str, float] = field(default_factory=dict)
    deployed: Mapping[str, float] = field(default_factory=dict)
    peak_equity: float = 0.0
    starting_capital: float = 0.0
    realized_pnl: float = 0.0

    def __post_init__(self) -> None:
        if not isinstance(self.allocated, MappingProxyType):
            object.__setattr__(
                self, "allocated", MappingProxyType(dict(self.allocated))
            )
        if not isinstance(self.deployed, MappingProxyType):
            object.__setattr__(
                self, "deployed", MappingProxyType(dict(self.deployed))
            )


# ── Custom exceptions ────────────────────────────────────────────


class InsufficientReserve(Exception):
    """Raised when a transition would violate the minimum reserve."""


class DeploymentCapExceeded(Exception):
    """Raised when total deployment would exceed the cap."""


class AllocationExceeded(Exception):
    """Raised when deployment would exceed a trader's allocation."""
