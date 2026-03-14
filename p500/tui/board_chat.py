"""BoardChat: Board-to-Director messaging widget.

Bottom input field for human directives, chat log above showing
conversation history between the Board (human) and the Director (AI).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from rich.text import Text
from textual.app import ComposeResult
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input, RichLog

from p500.messages import HumanDirective
from p500.tui.styles import DIRECTOR_PURPLE, FG_DEFAULT

# ── Shortcuts ─────────────────────────────────────────────────────

_SHORTCUTS: frozenset[str] = frozenset({"status", "halt", "resume", "kill"})


# ── Custom event ──────────────────────────────────────────────────


@dataclass
class BoardDirective(Message):
    """Posted when the Board submits a directive for the Director.

    Carries the raw text and the parsed HumanDirective message.
    The app can listen for this and route it to the Director's
    directive_queue.
    """

    text: str
    directive: HumanDirective | None = None
    shortcut: dict[str, str] | None = None


# ── Widget ────────────────────────────────────────────────────────


class BoardChat(Widget):
    """Chat widget: text input at bottom, scrolling log above.

    Shows human messages (default color, ``Board >`` prefix) and
    Director responses (purple, ``Director >`` prefix).
    """

    DEFAULT_CSS = """
    BoardChat {
        height: 100%;
        layout: vertical;
    }

    BoardChat #board-chat-log {
        height: 1fr;
        background: #24283b;
        border-bottom: solid #a9b1d6 30%;
        scrollbar-size: 1 1;
    }

    BoardChat #board-chat-input {
        dock: bottom;
        height: 3;
        background: #1a1b26;
        color: #c0caf5;
        border: solid #bb9af7;
    }
    """

    def compose(self) -> ComposeResult:
        yield RichLog(
            id="board-chat-log",
            highlight=True,
            markup=True,
            wrap=True,
        )
        yield Input(
            placeholder="Send directive to Director... (/status /halt /resume /kill <id>)",
            id="board-chat-input",
        )

    # ── Public API ────────────────────────────────────────────────

    def add_human_message(self, text: str) -> None:
        """Display a human (Board) message in the chat log."""
        chat_log = self.query_one("#board-chat-log", RichLog)
        styled = Text()
        styled.append("Board > ", style=f"bold {FG_DEFAULT}")
        styled.append(text, style=FG_DEFAULT)
        chat_log.write(styled)

    def add_director_response(self, text: str) -> None:
        """Display a Director response in the chat log (purple)."""
        chat_log = self.query_one("#board-chat-log", RichLog)
        styled = Text()
        styled.append("Director > ", style=f"bold {DIRECTOR_PURPLE}")
        styled.append(text, style=DIRECTOR_PURPLE)
        chat_log.write(styled)

    def parse_shortcut(self, text: str) -> dict[str, str] | None:
        """Parse a shortcut command from input text.

        Returns a dict with ``command`` (and ``trader_id`` for /kill),
        or ``None`` if the text is not a recognized shortcut.
        """
        stripped = text.strip()
        if not stripped.startswith("/"):
            return None

        parts = stripped[1:].split(maxsplit=1)
        command = parts[0].lower()

        if command not in _SHORTCUTS:
            return None

        result: dict[str, str] = {"command": command}

        if command == "kill" and len(parts) > 1:
            result["trader_id"] = parts[1].strip()

        return result

    # ── Event handlers ────────────────────────────────────────────

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Handle Enter key: wrap text in directive, post event, display."""
        text = event.value.strip()
        if not text:
            return

        # Clear the input field
        chat_input = self.query_one("#board-chat-input", Input)
        chat_input.value = ""

        # Display the human message in the log
        self.add_human_message(text)

        # Build the domain message
        directive = HumanDirective(
            text=text,
            timestamp=datetime.now(tz=timezone.utc),
        )

        # Check for shortcuts
        shortcut = self.parse_shortcut(text)

        # Post the custom event for the app to route
        self.post_message(
            BoardDirective(
                text=text,
                directive=directive,
                shortcut=shortcut,
            )
        )
