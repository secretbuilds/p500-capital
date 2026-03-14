"""P500App: main Textual Application for P500 Capital TUI."""

from __future__ import annotations

import asyncio
import time

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Input,
    TabbedContent,
    TabPane,
)

from p500.tui.board_chat import BoardChat, BoardDirective
from p500.tui.footer import P500Footer
from p500.tui.header import P500Header
from p500.tui.panel_firm import FirmOverview
from p500.tui.panel_traders import TraderRoster
from p500.tui.sidebar_files import FileManager
from p500.tui.sidebar_log import TradeLog
from p500.tui.styles import P500_CSS

# ── Constants ────────────────────────────────────────────────────

_ESC_CONFIRM_WINDOW_SECS = 3.0
_DEFAULT_KNOWLEDGE_DIR = "knowledge"


class P500App(App[None]):
    """P500 Capital — autonomous prediction-market trading TUI."""

    TITLE = "P500 Capital"

    CSS = P500_CSS

    BINDINGS = [
        Binding("f1", "help", "Help", show=False),
        Binding("f2", "traders_tab", "Traders", show=False),
        Binding("f5", "emergency_halt", "Kill", show=False),
        Binding("tab", "focus_next", "Next", show=False),
        Binding("shift+tab", "focus_previous", "Previous", show=False),
        Binding("ctrl+b", "board_chat", "Board Chat", show=False),
        Binding("escape", "quit_confirm", "Quit", show=False),
    ]

    def __init__(
        self,
        *,
        knowledge_dir: str = _DEFAULT_KNOWLEDGE_DIR,
        directive_queue: asyncio.Queue | None = None,
    ) -> None:
        super().__init__()
        self._knowledge_dir = knowledge_dir
        self._directive_queue = directive_queue
        self._last_esc_time: float = 0.0

    def compose(self) -> ComposeResult:
        yield P500Header(id="p500-header")
        with Horizontal(id="body"):
            yield FileManager(
                knowledge_dir=self._knowledge_dir, id="sidebar-left"
            )
            with Vertical(id="center-panel"):
                with TabbedContent(id="tabs"):
                    with TabPane("Firm", id="tab-firm"):
                        yield FirmOverview()
                    with TabPane("Traders", id="tab-traders"):
                        yield TraderRoster()
            yield TradeLog(id="sidebar-right")
        yield BoardChat(id="board-chat")
        yield P500Footer(id="p500-footer")

    # ── Actions ─────────────────────────────────────────────────────

    def action_help(self) -> None:
        """Show help overlay (stub)."""
        self.notify("Help panel coming soon", title="Help")

    def action_traders_tab(self) -> None:
        """Switch to the Traders tab."""
        tabs = self.query_one("#tabs", TabbedContent)
        tabs.active = "tab-traders"

    def action_emergency_halt(self) -> None:
        """Emergency halt — stop all trading (stub)."""
        self.notify("EMERGENCY HALT triggered", severity="error", title="HALT")

    def action_board_chat(self) -> None:
        """Focus the board chat input."""
        chat_input = self.query_one("#board-chat-input", Input)
        chat_input.focus()

    def action_quit_confirm(self) -> None:
        """Quit with double-ESC confirmation.

        First press within the window shows a warning notification.
        Second press within _ESC_CONFIRM_WINDOW_SECS actually exits.
        """
        now = time.monotonic()
        elapsed = now - self._last_esc_time

        if elapsed <= _ESC_CONFIRM_WINDOW_SECS:
            self._last_esc_time = 0.0
            self.exit()
        else:
            self._last_esc_time = now
            self.notify(
                "Press ESC again within 3s to quit",
                title="Confirm Quit",
                severity="warning",
            )

    # ── BoardDirective handler ──────────────────────────────────────

    def on_board_directive(self, message: BoardDirective) -> None:
        """Route BoardDirective messages to the directive queue.

        If no directive_queue was provided at construction, the message
        is silently dropped (useful for standalone TUI demos).
        """
        if self._directive_queue is not None and message.directive is not None:
            try:
                self._directive_queue.put_nowait(message.directive)
            except asyncio.QueueFull:
                self.notify(
                    "Directive queue full — try again",
                    severity="error",
                    title="Queue Full",
                )


def run() -> None:
    """Entry point for running the TUI."""
    app = P500App()
    app.run()


if __name__ == "__main__":
    run()
