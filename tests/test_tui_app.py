"""Tests for the P500 Capital TUI app shell and layout."""

from __future__ import annotations

import re
import time

import pytest

from p500.tui.app import P500App
from p500.tui.board_chat import BoardChat
from p500.tui.events import (
    DirectorAction,
    PortfolioUpdate,
    SystemStatusChange,
    TradeExecuted,
    TraderUpdate,
)
from p500.tui.footer import P500Footer
from p500.tui.header import P500Header
from p500.tui.panel_firm import FirmOverview
from p500.tui.panel_traders import TraderRoster
from p500.tui.sidebar_files import FileManager
from p500.tui.sidebar_log import TradeLog
from p500.tui.styles import ALL_COLORS, P500_CSS

HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


# ── Style constants ────────────────────────────────────────────────


class TestColorConstants:
    """Verify Tokyo Night color constants are valid hex strings."""

    def test_all_colors_are_valid_hex(self) -> None:
        for color in ALL_COLORS:
            assert HEX_COLOR_RE.match(color), f"{color} is not a valid hex color"

    def test_color_count(self) -> None:
        assert len(ALL_COLORS) == 12

    def test_css_string_is_nonempty(self) -> None:
        assert len(P500_CSS) > 100


# ── Event types ────────────────────────────────────────────────────


class TestEvents:
    """Verify custom event dataclasses instantiate correctly."""

    def test_portfolio_update(self) -> None:
        event = PortfolioUpdate(data={"capital": 100_000})
        assert event.data["capital"] == 100_000

    def test_trader_update(self) -> None:
        event = TraderUpdate(trader_id="t1", data={"pnl": 42.0})
        assert event.trader_id == "t1"
        assert event.data["pnl"] == 42.0

    def test_trade_executed(self) -> None:
        event = TradeExecuted(trade={"symbol": "AAPL", "side": "buy"})
        assert event.trade["symbol"] == "AAPL"

    def test_director_action(self) -> None:
        event = DirectorAction(action="rebalance", details={"target": "equal"})
        assert event.action == "rebalance"

    def test_system_status_change(self) -> None:
        event = SystemStatusChange(status="DEGRADED", reason="API timeout")
        assert event.status == "DEGRADED"
        assert event.reason == "API timeout"

    def test_system_status_default_reason(self) -> None:
        event = SystemStatusChange(status="ACTIVE")
        assert event.reason == ""


# ── App integration tests ──────────────────────────────────────────


@pytest.mark.asyncio
class TestP500AppStartup:
    """Verify the TUI app shell starts and mounts expected widgets."""

    async def test_app_starts_without_error(self) -> None:
        app = P500App()
        async with app.run_test() as pilot:
            assert pilot.app.title == "P500 Capital"

    async def test_header_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            header = app.query_one("#p500-header", P500Header)
            assert header is not None

    async def test_footer_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            footer = app.query_one("#p500-footer", P500Footer)
            assert footer is not None

    async def test_left_sidebar_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            sidebar = app.query_one("#sidebar-left", FileManager)
            assert sidebar is not None

    async def test_right_sidebar_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            sidebar = app.query_one("#sidebar-right", TradeLog)
            assert sidebar is not None

    async def test_center_panel_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            center = app.query_one("#center-panel")
            assert center is not None

    async def test_tabbed_content_is_mounted(self) -> None:
        from textual.widgets import TabbedContent

        app = P500App()
        async with app.run_test():
            tabs = app.query_one("#tabs", TabbedContent)
            assert tabs is not None

    async def test_board_chat_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            chat = app.query_one("#board-chat", BoardChat)
            assert chat is not None

    async def test_board_chat_input_exists(self) -> None:
        from textual.widgets import Input

        app = P500App()
        async with app.run_test():
            chat_input = app.query_one("#board-chat-input", Input)
            assert chat_input is not None

    async def test_firm_overview_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            firm = app.query_one(FirmOverview)
            assert firm is not None

    async def test_trader_roster_is_mounted(self) -> None:
        app = P500App()
        async with app.run_test():
            roster = app.query_one(TraderRoster)
            assert roster is not None


@pytest.mark.asyncio
class TestP500AppActions:
    """Verify key-binding actions work."""

    async def test_traders_tab_action(self) -> None:
        from textual.widgets import TabbedContent

        app = P500App()
        async with app.run_test() as pilot:
            await pilot.press("f2")
            tabs = app.query_one("#tabs", TabbedContent)
            assert tabs.active == "tab-traders"

    async def test_board_chat_focus(self) -> None:
        from textual.widgets import Input

        app = P500App()
        async with app.run_test() as pilot:
            await pilot.press("ctrl+b")
            chat_input = app.query_one("#board-chat-input", Input)
            assert chat_input.has_focus


@pytest.mark.asyncio
class TestEscConfirmation:
    """Verify double-ESC quit confirmation behavior."""

    async def test_single_esc_does_not_quit(self) -> None:
        app = P500App()
        async with app.run_test() as pilot:
            await pilot.press("escape")
            # App should still be running — it only notified
            assert pilot.app.is_running

    async def test_double_esc_quits(self) -> None:
        app = P500App()
        async with app.run_test() as pilot:
            await pilot.press("escape")
            await pilot.press("escape")
            # After double-ESC the app should have exited
            assert not pilot.app.is_running

    async def test_esc_after_timeout_does_not_quit(self) -> None:
        app = P500App()
        async with app.run_test() as pilot:
            # Simulate a first press that happened long ago
            app._last_esc_time = time.monotonic() - 10.0
            await pilot.press("escape")
            # Should NOT have quit — the window expired
            assert pilot.app.is_running
