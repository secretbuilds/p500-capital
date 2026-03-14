"""FirmOverview: capital, deployment, heat zone display widget."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.widgets import Static

from p500.tui.events import PortfolioUpdate
from p500.tui.styles import (
    DIRECTOR_PURPLE,
    PNL_GREEN,
    PNL_RED,
    WARNING_YELLOW,
)

# ── Heat zone color mapping ──────────────────────────────────────

HEAT_ZONE_COLORS: dict[str, str] = {
    "GREEN": "#9ece6a",
    "YELLOW": "#e0af68",
    "ORANGE": "#ff9e64",
    "RED": "#f7768e",
    "BLACK": "#414868",
}


def _format_currency(value: float) -> str:
    """Format a float as a USD currency string with commas."""
    if value < 0:
        return f"-${abs(value):,.2f}"
    return f"${value:,.2f}"


def _format_pnl(value: float) -> str:
    """Format PnL with sign prefix and color markup."""
    if value > 0:
        return f"[bold {PNL_GREEN}]+{_format_currency(value)}[/]"
    if value < 0:
        return f"[bold {PNL_RED}]{_format_currency(value)}[/]"
    return f"[bold]{_format_currency(0.0)}[/]"


def _heat_zone_markup(zone: str) -> str:
    """Return Rich markup for the heat zone with color-coded background."""
    color = HEAT_ZONE_COLORS.get(zone, HEAT_ZONE_COLORS["GREEN"])
    return f"[bold on {color}] {zone} [/]"


class FirmOverview(Static):
    """Panel 1: Firm overview showing bankroll, deployment, heat zone.

    Displays total equity, starting capital, unrealized P&L, drawdown,
    heat zone (color-coded), reserve/deployment percentages, Director's
    last action, and a HALTED banner when the circuit breaker is active.
    """

    DEFAULT_CSS = """
    FirmOverview {
        height: 100%;
        padding: 1 2;
    }

    #halted-banner {
        background: #f7768e;
        color: #1a1b26;
        text-align: center;
        text-style: bold;
        width: 100%;
        height: 1;
    }

    #equity-value {
        text-style: bold;
        color: #c0caf5;
    }

    .firm-label {
        color: #a9b1d6;
    }

    .firm-separator {
        color: #414868;
        height: 1;
    }
    """

    def compose(self) -> ComposeResult:
        yield Static(
            "[bold #f7768e] CIRCUIT BREAKER ACTIVE -- TRADING HALTED [/]",
            id="halted-banner",
            markup=True,
        )
        yield Static("", id="equity-value", markup=True)
        yield Static("", id="starting-capital", markup=True)
        yield Static("", id="pnl-value", markup=True)
        yield Static("", id="drawdown-value", markup=True)
        yield Static("", id="heat-zone-value", markup=True)
        yield Static("", classes="firm-separator")
        yield Static("", id="reserve-value", markup=True)
        yield Static("", id="deployment-value", markup=True)
        yield Static("", classes="firm-separator")
        yield Static("", id="director-action", markup=True)

    def on_mount(self) -> None:
        """Set initial display state."""
        self._apply_defaults()

    def _apply_defaults(self) -> None:
        """Render default (zeroed) portfolio state."""
        self.update_portfolio({
            "total_equity": 0.0,
            "starting_capital": 0.0,
            "unrealized_pnl": 0.0,
            "drawdown_pct": 0.0,
            "heat_zone": "GREEN",
            "reserve_pct": 0.0,
            "deployment_pct": 0.0,
            "director_last_action": "--",
            "is_halted": False,
        })

    def update_portfolio(self, data: dict[str, Any]) -> None:
        """Update all displayed values from a portfolio data dict.

        Expected keys: total_equity, starting_capital, unrealized_pnl,
        drawdown_pct, heat_zone, reserve_pct, deployment_pct,
        director_last_action, is_halted.
        """
        total_equity = data.get("total_equity", 0.0)
        starting_capital = data.get("starting_capital", 0.0)
        unrealized_pnl = data.get("unrealized_pnl", 0.0)
        drawdown_pct = data.get("drawdown_pct", 0.0)
        heat_zone = data.get("heat_zone", "GREEN")
        reserve_pct = data.get("reserve_pct", 0.0)
        deployment_pct = data.get("deployment_pct", 0.0)
        director_last_action = data.get("director_last_action", "--")
        is_halted = data.get("is_halted", False)

        # Halted banner
        halted_banner = self.query_one("#halted-banner", Static)
        halted_banner.display = is_halted

        # Total equity (large, prominent)
        equity_label = self.query_one("#equity-value", Static)
        equity_label.update(
            f"[bold #c0caf5]Total Equity  {_format_currency(total_equity)}[/]"
        )

        # Starting capital
        start_label = self.query_one("#starting-capital", Static)
        start_label.update(
            f"[#a9b1d6]Starting Capital  {_format_currency(starting_capital)}[/]"
        )

        # Unrealized P&L
        pnl_label = self.query_one("#pnl-value", Static)
        pnl_label.update(f"Unrealized P&L  {_format_pnl(unrealized_pnl)}")

        # Drawdown
        dd_label = self.query_one("#drawdown-value", Static)
        if drawdown_pct > 10.0:
            dd_color = PNL_RED
        elif drawdown_pct > 5.0:
            dd_color = WARNING_YELLOW
        else:
            dd_color = PNL_GREEN
        dd_label.update(
            f"[#a9b1d6]Drawdown[/]  [{dd_color}]{drawdown_pct:.1f}%[/]"
        )

        # Heat zone
        hz_label = self.query_one("#heat-zone-value", Static)
        hz_label.update(f"[#a9b1d6]Heat Zone[/]  {_heat_zone_markup(heat_zone)}")

        # Reserve %
        reserve_label = self.query_one("#reserve-value", Static)
        reserve_bar = _bar(reserve_pct)
        reserve_label.update(
            f"[#a9b1d6]Reserve[/]   {reserve_bar} {reserve_pct:.1f}%"
        )

        # Deployment %
        deploy_label = self.query_one("#deployment-value", Static)
        deploy_bar = _bar(deployment_pct)
        deploy_label.update(
            f"[#a9b1d6]Deployed[/]  {deploy_bar} {deployment_pct:.1f}%"
        )

        # Director's last action
        action_label = self.query_one("#director-action", Static)
        action_label.update(
            f"[{DIRECTOR_PURPLE}]Director[/]  {director_last_action}"
        )

    # ── Message handler ───────────────────────────────────────────

    def on_portfolio_update(self, message: PortfolioUpdate) -> None:
        """Handle PortfolioUpdate messages from the event bus."""
        self.update_portfolio(message.data)


def _bar(pct: float, width: int = 10) -> str:
    """Render a simple text progress bar."""
    filled = int(round(pct / 100.0 * width))
    filled = max(0, min(filled, width))
    empty = width - filled
    return f"[#9ece6a]{'|' * filled}[/][#414868]{'|' * empty}[/]"
