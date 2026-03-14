"""Tests for TraderRoster widget — DataTable of all active traders."""

from __future__ import annotations

import pytest

from textual.app import App, ComposeResult
from textual.widgets import DataTable

from p500.tui.panel_traders import TraderRoster

# ── Fixtures ──────────────────────────────────────────────────────────


SAMPLE_TRADERS: list[dict] = [
    {
        "trader_id": "t-aapl-01",
        "ticker": "AAPL",
        "contract_type": "CALL",
        "status": "ACTIVE",
        "allocated": 10_000.0,
        "deployed": 7_500.0,
        "pnl_today": 320.50,
        "pnl_total": 1_250.00,
        "win_rate": 0.72,
    },
    {
        "trader_id": "t-tsla-01",
        "ticker": "TSLA",
        "contract_type": "PUT",
        "status": "PAUSED",
        "allocated": 5_000.0,
        "deployed": 2_000.0,
        "pnl_today": -150.25,
        "pnl_total": -420.00,
        "win_rate": 0.45,
    },
    {
        "trader_id": "t-spy-01",
        "ticker": "SPY",
        "contract_type": "CALL",
        "status": "KILLED",
        "allocated": 8_000.0,
        "deployed": 0.0,
        "pnl_today": 0.0,
        "pnl_total": 600.00,
        "win_rate": 0.60,
    },
]


class TraderRosterApp(App[None]):
    """Minimal app that hosts a TraderRoster for testing."""

    def compose(self) -> ComposeResult:
        yield TraderRoster(id="roster")


# ── Mount & structure ─────────────────────────────────────────────────


@pytest.mark.asyncio
class TestTraderRosterMount:
    """Widget mounts and has correct column structure."""

    async def test_mounts_without_error(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            assert roster is not None

    async def test_contains_data_table(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            table = roster.query_one(DataTable)
            assert table is not None

    async def test_column_headers_present(self) -> None:
        expected = [
            "Trader ID",
            "Ticker",
            "Type",
            "Status",
            "Allocated",
            "Deployed",
            "PnL Today",
            "PnL Total",
            "Win Rate",
        ]
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            table = roster.query_one(DataTable)
            labels = [col.label.plain for col in table.columns.values()]
            assert labels == expected

    async def test_starts_with_zero_rows(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            table = roster.query_one(DataTable)
            assert table.row_count == 0


# ── update_traders ────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestUpdateTraders:
    """Bulk update replaces all rows."""

    async def test_populates_correct_row_count(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.update_traders(SAMPLE_TRADERS)
            table = roster.query_one(DataTable)
            assert table.row_count == 3

    async def test_replaces_existing_rows(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.update_traders(SAMPLE_TRADERS)
            roster.update_traders(SAMPLE_TRADERS[:1])
            table = roster.query_one(DataTable)
            assert table.row_count == 1

    async def test_empty_list_clears_table(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.update_traders(SAMPLE_TRADERS)
            roster.update_traders([])
            table = roster.query_one(DataTable)
            assert table.row_count == 0


# ── add_trader / remove_trader ────────────────────────────────────────


@pytest.mark.asyncio
class TestAddRemoveTrader:
    """Single-row add and remove operations."""

    async def test_add_trader_increments_count(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.add_trader(SAMPLE_TRADERS[0])
            table = roster.query_one(DataTable)
            assert table.row_count == 1

    async def test_remove_trader_decrements_count(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.update_traders(SAMPLE_TRADERS)
            roster.remove_trader("t-aapl-01")
            table = roster.query_one(DataTable)
            assert table.row_count == 2

    async def test_remove_nonexistent_trader_is_noop(self) -> None:
        app = TraderRosterApp()
        async with app.run_test():
            roster = app.query_one("#roster", TraderRoster)
            roster.update_traders(SAMPLE_TRADERS)
            roster.remove_trader("t-nonexistent")
            table = roster.query_one(DataTable)
            assert table.row_count == 3
