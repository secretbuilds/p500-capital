"""Tests for FirmOverview widget — Panel 1 in the P500 Capital TUI."""

from __future__ import annotations

import pytest

from textual.app import App, ComposeResult
from textual.widgets import Static

from p500.tui.panel_firm import FirmOverview
from p500.tui.events import PortfolioUpdate
from p500.tui.styles import PNL_GREEN, PNL_RED


# ── Helpers ────────────────────────────────────────────────────────


def _make_portfolio_data(**overrides: object) -> dict:
    """Return a valid portfolio data dict with sensible defaults."""
    defaults: dict = {
        "total_equity": 100_000.00,
        "starting_capital": 100_000.00,
        "unrealized_pnl": 0.0,
        "drawdown_pct": 0.0,
        "heat_zone": "GREEN",
        "reserve_pct": 50.0,
        "deployment_pct": 50.0,
        "director_last_action": "Initialized",
        "is_halted": False,
    }
    return {**defaults, **overrides}


def _get_markup(widget: Static) -> str:
    """Extract the raw markup string from a Static widget."""
    return str(widget._Static__content)  # type: ignore[attr-defined]


class FirmOverviewApp(App[None]):
    """Minimal app that hosts a FirmOverview widget for testing."""

    CSS = """
    Screen { background: #1a1b26; }
    """

    def compose(self) -> ComposeResult:
        yield FirmOverview(id="firm-overview")


# ── Mount tests ───────────────────────────────────────────────────


@pytest.mark.asyncio
class TestFirmOverviewMount:
    """FirmOverview widget mounts and renders default state."""

    async def test_mounts_without_error(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            assert widget is not None

    async def test_default_equity_displayed(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            equity_label = widget.query_one("#equity-value", Static)
            assert "$0.00" in _get_markup(equity_label)

    async def test_halted_banner_hidden_by_default(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            halted_banner = widget.query_one("#halted-banner", Static)
            assert not halted_banner.display


# ── update_portfolio tests ────────────────────────────────────────


@pytest.mark.asyncio
class TestFirmOverviewUpdate:
    """update_portfolio() refreshes all displayed values."""

    async def test_equity_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(total_equity=123_456.78))
            markup = _get_markup(widget.query_one("#equity-value", Static))
            assert "$123,456.78" in markup

    async def test_starting_capital_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(starting_capital=50_000.00))
            markup = _get_markup(widget.query_one("#starting-capital", Static))
            assert "$50,000.00" in markup

    async def test_drawdown_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(drawdown_pct=12.5))
            markup = _get_markup(widget.query_one("#drawdown-value", Static))
            assert "12.5%" in markup

    async def test_reserve_pct_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(reserve_pct=75.0))
            markup = _get_markup(widget.query_one("#reserve-value", Static))
            assert "75.0%" in markup

    async def test_deployment_pct_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(deployment_pct=25.0))
            markup = _get_markup(widget.query_one("#deployment-value", Static))
            assert "25.0%" in markup

    async def test_director_action_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(
                _make_portfolio_data(director_last_action="Rebalanced portfolio")
            )
            markup = _get_markup(widget.query_one("#director-action", Static))
            assert "Rebalanced portfolio" in markup

    async def test_heat_zone_updates(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(heat_zone="RED"))
            markup = _get_markup(widget.query_one("#heat-zone-value", Static))
            assert "RED" in markup


# ── PnL color tests ──────────────────────────────────────────────


@pytest.mark.asyncio
class TestFirmOverviewPnlColors:
    """Positive PnL is green, negative PnL is red."""

    async def test_positive_pnl_green(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(unrealized_pnl=5_000.0))
            markup = _get_markup(widget.query_one("#pnl-value", Static))
            assert "+$5,000.00" in markup
            assert PNL_GREEN in markup

    async def test_negative_pnl_red(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(unrealized_pnl=-2_500.0))
            markup = _get_markup(widget.query_one("#pnl-value", Static))
            assert "-$2,500.00" in markup
            assert PNL_RED in markup

    async def test_zero_pnl_green(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(unrealized_pnl=0.0))
            markup = _get_markup(widget.query_one("#pnl-value", Static))
            assert "$0.00" in markup


# ── Halted banner tests ──────────────────────────────────────────


@pytest.mark.asyncio
class TestFirmOverviewHalted:
    """HALTED banner toggles visibility based on is_halted."""

    async def test_halted_visible_when_true(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(is_halted=True))
            halted_banner = widget.query_one("#halted-banner", Static)
            assert halted_banner.display

    async def test_halted_hidden_when_false(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            # First enable, then disable
            widget.update_portfolio(_make_portfolio_data(is_halted=True))
            widget.update_portfolio(_make_portfolio_data(is_halted=False))
            halted_banner = widget.query_one("#halted-banner", Static)
            assert not halted_banner.display

    async def test_halted_banner_text(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test():
            widget = app.query_one("#firm-overview", FirmOverview)
            widget.update_portfolio(_make_portfolio_data(is_halted=True))
            halted_banner = widget.query_one("#halted-banner", Static)
            assert "HALTED" in _get_markup(halted_banner)


# ── PortfolioUpdate message handling ─────────────────────────────


@pytest.mark.asyncio
class TestFirmOverviewMessage:
    """FirmOverview responds to PortfolioUpdate messages."""

    async def test_handles_portfolio_update_message(self) -> None:
        app = FirmOverviewApp()
        async with app.run_test() as pilot:
            widget = app.query_one("#firm-overview", FirmOverview)
            data = _make_portfolio_data(total_equity=200_000.0)
            widget.post_message(PortfolioUpdate(data=data))
            await pilot.pause()
            markup = _get_markup(widget.query_one("#equity-value", Static))
            assert "$200,000.00" in markup
