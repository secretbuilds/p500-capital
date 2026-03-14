"""P500Footer: bottom key-binding hint bar."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Static

from p500.tui.styles import BG_LIGHTER, FG_DEFAULT, TRADER_BLUE

# ── Key binding display text ────────────────────────────────────

_BINDINGS_TEXT = (
    f" [bold {TRADER_BLUE}]F1[/]:Help  "
    f"[bold {TRADER_BLUE}]F2[/]:Traders  "
    f"[bold {TRADER_BLUE}]F5[/]:Halt  "
    f"[bold {TRADER_BLUE}]Ctrl+B[/]:Chat  "
    f"[bold {TRADER_BLUE}]ESC[/]:Quit"
)


class P500Footer(Static):
    """Bottom bar displaying key bindings in subdued colors.

    Static content — no public update methods.
    """

    DEFAULT_CSS = f"""
    P500Footer {{
        dock: bottom;
        height: 1;
        background: {BG_LIGHTER};
        color: {FG_DEFAULT};
        content-align: left middle;
    }}
    """

    def compose(self) -> ComposeResult:
        yield Static(_BINDINGS_TEXT, id="footer-bindings", markup=True)
