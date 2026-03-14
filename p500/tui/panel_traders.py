"""TraderRoster: DataTable of all traders with status, allocation, and P&L."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import DataTable, Static
from textual.widgets._data_table import RowDoesNotExist

from rich.text import Text

from p500.tui.events import TraderUpdate
from p500.tui.styles import PNL_GREEN, PNL_RED, WARNING_YELLOW

# ── Constants ─────────────────────────────────────────────────────────

_STATUS_COLORS: dict[str, str] = {
    "ACTIVE": "#9ece6a",
    "PAUSED": "#e0af68",
    "KILLED": "#565f89",
}

_COLUMNS: tuple[str, ...] = (
    "Trader ID",
    "Ticker",
    "Type",
    "Status",
    "Allocated",
    "Deployed",
    "PnL Today",
    "PnL Total",
    "Win Rate",
)


def _pnl_text(value: float) -> Text:
    """Return a Rich Text with green/red coloring based on sign."""
    sign = "+" if value > 0 else ""
    color = PNL_GREEN if value >= 0 else PNL_RED
    return Text(f"{sign}{value:,.2f}", style=color)


def _status_text(status: str) -> Text:
    """Return a Rich Text with status-appropriate coloring."""
    color = _STATUS_COLORS.get(status, "#a9b1d6")
    return Text(status, style=color)


def _money_text(value: float) -> Text:
    """Return a formatted dollar amount."""
    return Text(f"${value:,.2f}")


def _win_rate_text(rate: float) -> Text:
    """Return win rate as a percentage with color."""
    pct = rate * 100
    color = PNL_GREEN if pct >= 55 else (WARNING_YELLOW if pct >= 45 else PNL_RED)
    return Text(f"{pct:.1f}%", style=color)


def _trader_row(trader: dict) -> tuple:
    """Build a row tuple of Rich Text objects from a trader dict."""
    return (
        Text(trader["trader_id"]),
        Text(trader["ticker"]),
        Text(trader["contract_type"]),
        _status_text(trader["status"]),
        _money_text(trader["allocated"]),
        _money_text(trader["deployed"]),
        _pnl_text(trader["pnl_today"]),
        _pnl_text(trader["pnl_total"]),
        _win_rate_text(trader["win_rate"]),
    )


# ── Widget ────────────────────────────────────────────────────────────


class TraderRoster(Static):
    """Panel 2: DataTable showing all traders and their current state.

    Columns: Trader ID, Ticker, Type, Status, Allocated, Deployed,
    PnL Today, PnL Total, Win Rate.
    """

    DEFAULT_CSS = """
    TraderRoster {
        height: 100%;
    }

    TraderRoster DataTable {
        height: 100%;
    }
    """

    def compose(self) -> ComposeResult:
        table: DataTable[str] = DataTable(id="trader-table")
        for col_label in _COLUMNS:
            table.add_column(col_label, key=col_label)
        yield table

    # ── Public API ────────────────────────────────────────────────

    def update_traders(self, traders: list[dict]) -> None:
        """Replace all rows with the given trader list.

        Each dict must have keys: trader_id, ticker, contract_type,
        status, allocated, deployed, pnl_today, pnl_total, win_rate.
        """
        table = self.query_one(DataTable)
        table.clear()
        for trader in traders:
            table.add_row(*_trader_row(trader), key=trader["trader_id"])

    def add_trader(self, trader: dict) -> None:
        """Append a single trader row to the table."""
        table = self.query_one(DataTable)
        table.add_row(*_trader_row(trader), key=trader["trader_id"])

    def remove_trader(self, trader_id: str) -> None:
        """Remove a trader row by ID. No-op if the trader is not found."""
        table = self.query_one(DataTable)
        try:
            table.remove_row(trader_id)
        except (KeyError, RowDoesNotExist):
            pass

    # ── Event handling ────────────────────────────────────────────

    def on_trader_update(self, event: TraderUpdate) -> None:
        """Handle a TraderUpdate message by updating or adding the row."""
        trader = {"trader_id": event.trader_id, **event.data}
        table = self.query_one(DataTable)
        try:
            table.remove_row(event.trader_id)
        except (KeyError, RowDoesNotExist):
            pass
        table.add_row(*_trader_row(trader), key=event.trader_id)
