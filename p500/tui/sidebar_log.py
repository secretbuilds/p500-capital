"""TradeLog: real-time RichLog of trades, Director actions, and system events."""

from __future__ import annotations

from collections import deque
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import RichLog

from p500.tui.events import DirectorAction, TradeExecuted
from p500.tui.styles import (
    DIRECTOR_PURPLE,
    FG_DEFAULT,
    PNL_GREEN,
    PNL_RED,
    WARNING_YELLOW,
)

MAX_ENTRIES = 100

_STATUS_COLORS: dict[str, str] = {
    "won": PNL_GREEN,
    "lost": PNL_RED,
    "pending": WARNING_YELLOW,
}


def _format_trade(trade: dict[str, Any]) -> Text:
    """Format a trade dict into a color-coded Rich Text line.

    Format: [HH:MM] AAPL YES +5.2% $450 -> +$23.40
    """
    ts = trade.get("timestamp", "--:--")
    ticker = trade.get("ticker", "???")
    side = trade.get("side", "?")
    edge = trade.get("edge", 0.0)
    size = trade.get("size", 0)
    status = trade.get("status", "pending")
    pnl = trade.get("pnl", 0.0)

    color = _STATUS_COLORS.get(status, FG_DEFAULT)

    edge_sign = "+" if edge >= 0 else ""
    pnl_sign = "+" if pnl >= 0 else ""

    line = f"[{ts}] {ticker} {side} {edge_sign}{edge:.1f}% ${size} \u2192 {pnl_sign}${pnl:.2f}"

    return Text(line, style=color)


def _format_director_action(action: str, timestamp: str) -> Text:
    """Format a Director action as a purple Rich Text line."""
    line = f"[{timestamp}] \U0001f916 Director: {action}"
    return Text(line, style=DIRECTOR_PURPLE)


def _format_system_event(event: str, timestamp: str) -> Text:
    """Format a system event as a default-color Rich Text line."""
    line = f"[{timestamp}] \u2699\ufe0f {event}"
    return Text(line, style=FG_DEFAULT)


class TradeLog(Widget):
    """Scrolling log of trades, Director actions, and system events.

    Displays up to MAX_ENTRIES entries in reverse chronological order
    (newest at top). Entries are color-coded by status.
    """

    DEFAULT_CSS = """
    TradeLog {
        height: 100%;
    }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._entries: deque[Text] = deque(maxlen=MAX_ENTRIES)

    def compose(self) -> ComposeResult:
        yield RichLog(id="trade-log-inner", highlight=False, markup=False)

    @property
    def entry_count(self) -> int:
        """Return the current number of displayed entries."""
        return len(self._entries)

    def _append_entry(self, entry: Text) -> None:
        """Append an entry, enforcing the max-entries cap.

        When the deque is full, the oldest entry is automatically dropped.
        The RichLog is cleared and re-written so newest entries appear at top.
        """
        self._entries.appendleft(entry)
        self._rebuild_log()

    def _rebuild_log(self) -> None:
        """Clear and rewrite the RichLog from the entries deque."""
        rich_log = self.query_one("#trade-log-inner", RichLog)
        rich_log.clear()
        for entry in self._entries:
            rich_log.write(entry)

    def add_trade(self, trade: dict[str, Any]) -> None:
        """Add a trade entry to the log.

        Args:
            trade: Dict with keys: timestamp, ticker, side, edge, size,
                   status ("won"/"lost"/"pending"), pnl.
        """
        self._append_entry(_format_trade(trade))

    def add_director_action(self, action: str, timestamp: str) -> None:
        """Add a Director action entry (purple).

        Args:
            action: Description of the Director action.
            timestamp: HH:MM timestamp string.
        """
        self._append_entry(_format_director_action(action, timestamp))

    def add_system_event(self, event: str, timestamp: str) -> None:
        """Add a system event entry.

        Args:
            event: Description of the system event.
            timestamp: HH:MM timestamp string.
        """
        self._append_entry(_format_system_event(event, timestamp))

    def on_mount(self) -> None:
        """Handle TradeExecuted and DirectorAction messages."""

    def handle_trade_executed(self, message: TradeExecuted) -> None:
        """Handle a TradeExecuted event from the message bus."""
        self.add_trade(message.trade)

    def handle_director_action(self, message: DirectorAction) -> None:
        """Handle a DirectorAction event from the message bus."""
        timestamp = message.details.get("timestamp", "--:--")
        self.add_director_action(message.action, timestamp)
