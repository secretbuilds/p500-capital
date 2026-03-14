"""Custom Textual event types for P500 Capital TUI widget communication."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from textual.message import Message


@dataclass
class PortfolioUpdate(Message):
    """Triggers FirmOverview refresh with new portfolio data."""

    data: dict[str, Any]


@dataclass
class TraderUpdate(Message):
    """Triggers TraderRoster refresh when a trader's state changes."""

    trader_id: str
    data: dict[str, Any]


@dataclass
class TradeExecuted(Message):
    """New trade executed — append to TradeLog."""

    trade: dict[str, Any]


@dataclass
class DirectorAction(Message):
    """Director took an action (allocation, rebalance, etc.)."""

    action: str
    details: dict[str, Any]


@dataclass
class SystemStatusChange(Message):
    """System status changed (ACTIVE / DEGRADED / HALTED)."""

    status: str
    reason: str = ""
