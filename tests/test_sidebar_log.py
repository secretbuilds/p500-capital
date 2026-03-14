"""Tests for the TradeLog widget in the right sidebar."""

from __future__ import annotations

import pytest

from textual.app import App, ComposeResult
from textual.widgets import RichLog

from p500.tui.sidebar_log import TradeLog


class TradeLogTestApp(App[None]):
    """Minimal app to host TradeLog for testing."""

    def compose(self) -> ComposeResult:
        yield TradeLog(id="trade-log")


def _make_trade(
    *,
    timestamp: str = "14:32",
    ticker: str = "AAPL",
    side: str = "YES",
    edge: float = 5.2,
    size: int = 450,
    status: str = "won",
    pnl: float = 23.40,
) -> dict:
    return {
        "timestamp": timestamp,
        "ticker": ticker,
        "side": side,
        "edge": edge,
        "size": size,
        "status": status,
        "pnl": pnl,
    }


@pytest.mark.asyncio
class TestTradeLogMount:
    """Verify TradeLog mounts without error."""

    async def test_widget_mounts(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            assert widget is not None

    async def test_widget_contains_rich_log(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            rich_log = widget.query_one(RichLog)
            assert rich_log is not None


@pytest.mark.asyncio
class TestTradeLogAddTrade:
    """Verify add_trade adds entries correctly."""

    async def test_add_trade_creates_entry(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_trade(_make_trade())
            assert widget.entry_count == 1

    async def test_add_won_trade(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_trade(_make_trade(status="won", pnl=23.40))
            assert widget.entry_count == 1

    async def test_add_lost_trade(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_trade(_make_trade(status="lost", pnl=-15.00))
            assert widget.entry_count == 1

    async def test_add_pending_trade(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_trade(_make_trade(status="pending", pnl=0.0))
            assert widget.entry_count == 1

    async def test_add_multiple_trades(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_trade(_make_trade(ticker="AAPL"))
            widget.add_trade(_make_trade(ticker="NVDA"))
            widget.add_trade(_make_trade(ticker="TSLA"))
            assert widget.entry_count == 3


@pytest.mark.asyncio
class TestTradeLogMaxEntries:
    """Verify maximum 100 entries enforced."""

    async def test_max_100_entries(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            for i in range(101):
                widget.add_trade(_make_trade(ticker=f"T{i}"))
            assert widget.entry_count == 100


@pytest.mark.asyncio
class TestTradeLogDirectorAction:
    """Verify add_director_action works."""

    async def test_add_director_action(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_director_action("Spawned trader-3 for NVDA", "14:35")
            assert widget.entry_count == 1

    async def test_director_action_counts_toward_max(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            for i in range(50):
                widget.add_trade(_make_trade(ticker=f"T{i}"))
            for i in range(51):
                widget.add_director_action(f"Action {i}", "14:35")
            assert widget.entry_count == 100


@pytest.mark.asyncio
class TestTradeLogSystemEvent:
    """Verify add_system_event works."""

    async def test_add_system_event(self) -> None:
        app = TradeLogTestApp()
        async with app.run_test():
            widget = app.query_one("#trade-log", TradeLog)
            widget.add_system_event("System started", "14:00")
            assert widget.entry_count == 1
