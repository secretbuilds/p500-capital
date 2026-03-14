"""P500Header: top status bar showing firm name, system status, and VIX."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Static

from p500.tui.events import SystemStatusChange
from p500.tui.styles import (
    BG_LIGHTER,
    FG_BRIGHT,
    STATUS_ACTIVE,
    STATUS_DEGRADED,
    STATUS_HALTED,
)

# ── Status → color mapping ──────────────────────────────────────

_STATUS_COLORS: dict[str, str] = {
    "RUNNING": STATUS_ACTIVE,
    "DEGRADED": STATUS_DEGRADED,
    "HALTED": STATUS_HALTED,
}


def _status_markup(status: str) -> str:
    """Return Rich markup for a status string with the appropriate color."""
    color = _STATUS_COLORS.get(status, STATUS_ACTIVE)
    return f"[bold {color}]{status}[/]"


class P500Header(Static):
    """Top status bar: firm name (left), system status (center/right), VIX (right).

    Public API:
        update_status(status) — update displayed status with color
        update_vix(vix)       — update VIX display

    Responds to SystemStatusChange messages from the event bus.
    """

    DEFAULT_CSS = f"""
    P500Header {{
        dock: top;
        height: 1;
        background: {BG_LIGHTER};
        color: {FG_BRIGHT};
        layout: horizontal;
    }}

    P500Header #header-title {{
        width: 1fr;
        text-style: bold;
    }}

    P500Header #header-status {{
        width: auto;
        min-width: 16;
    }}

    P500Header #header-vix {{
        width: auto;
        min-width: 12;
    }}
    """

    def compose(self) -> ComposeResult:
        yield Static(
            "[bold]P500 CAPITAL[/]",
            id="header-title",
            markup=True,
        )
        yield Static(
            _status_markup("RUNNING"),
            id="header-status",
            markup=True,
        )
        yield Static(
            "VIX: --",
            id="header-vix",
            markup=True,
        )

    # ── Public API ────────────────────────────────────────────────

    def update_status(self, status: str) -> None:
        """Update the displayed system status with the appropriate color."""
        status_widget = self.query_one("#header-status", Static)
        status_widget.update(_status_markup(status))

    def update_vix(self, vix: float) -> None:
        """Update the VIX display."""
        vix_widget = self.query_one("#header-vix", Static)
        vix_widget.update(f"VIX: {vix:.1f}")

    # ── Message handler ──────────────────────────────────────────

    def on_system_status_change(self, message: SystemStatusChange) -> None:
        """Handle SystemStatusChange messages from the event bus."""
        self.update_status(message.status)
