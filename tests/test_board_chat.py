"""Tests for BoardChat widget — Board/Director messaging in P500 Capital TUI."""

from __future__ import annotations

import pytest

from textual.app import App, ComposeResult
from textual.widgets import Input, RichLog

from p500.tui.board_chat import BoardChat, BoardDirective


# ── Test harness ──────────────────────────────────────────────────


class BoardChatApp(App[None]):
    """Minimal app that hosts a BoardChat widget for testing."""

    CSS = """
    Screen { background: #1a1b26; }
    """

    def compose(self) -> ComposeResult:
        yield BoardChat(id="board-chat-widget")


# ── Mount tests ──────────────────────────────────────────────────


@pytest.mark.asyncio
class TestBoardChatMount:
    """BoardChat widget mounts and renders correctly."""

    async def test_mounts_without_error(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            assert widget is not None

    async def test_input_field_is_present(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            chat_input = app.query_one("#board-chat-input", Input)
            assert chat_input is not None

    async def test_input_field_is_focusable(self) -> None:
        app = BoardChatApp()
        async with app.run_test() as pilot:
            chat_input = app.query_one("#board-chat-input", Input)
            chat_input.focus()
            await pilot.pause()
            assert chat_input.has_focus

    async def test_chat_log_is_present(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            chat_log = app.query_one("#board-chat-log", RichLog)
            assert chat_log is not None


# ── Message display tests ────────────────────────────────────────


@pytest.mark.asyncio
class TestBoardChatMessages:
    """add_human_message and add_director_response display text."""

    async def test_add_human_message_displays(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            widget.add_human_message("Hello Director")
            chat_log = app.query_one("#board-chat-log", RichLog)
            # RichLog stores lines internally; verify at least one line was written
            assert len(chat_log.lines) > 0

    async def test_add_director_response_displays(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            widget.add_director_response("Acknowledged, standing by.")
            chat_log = app.query_one("#board-chat-log", RichLog)
            assert len(chat_log.lines) > 0

    async def test_multiple_messages_accumulate(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            widget.add_human_message("First")
            widget.add_director_response("Response 1")
            widget.add_human_message("Second")
            chat_log = app.query_one("#board-chat-log", RichLog)
            assert len(chat_log.lines) == 3


# ── Shortcut parsing tests ───────────────────────────────────────


@pytest.mark.asyncio
class TestBoardChatShortcuts:
    """Shortcut commands are recognized and parsed correctly."""

    async def test_halt_shortcut_recognized(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("/halt")
            assert parsed is not None
            assert parsed["command"] == "halt"

    async def test_resume_shortcut_recognized(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("/resume")
            assert parsed is not None
            assert parsed["command"] == "resume"

    async def test_status_shortcut_recognized(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("/status")
            assert parsed is not None
            assert parsed["command"] == "status"

    async def test_kill_shortcut_with_trader_id(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("/kill trader_42")
            assert parsed is not None
            assert parsed["command"] == "kill"
            assert parsed["trader_id"] == "trader_42"

    async def test_unknown_text_is_not_shortcut(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("just a normal message")
            assert parsed is None

    async def test_unknown_slash_is_not_shortcut(self) -> None:
        app = BoardChatApp()
        async with app.run_test():
            widget = app.query_one("#board-chat-widget", BoardChat)
            parsed = widget.parse_shortcut("/unknown_cmd")
            assert parsed is None


# ── BoardDirective event tests ────────────────────────────────────


@pytest.mark.asyncio
class TestBoardDirectiveEvent:
    """BoardDirective event carries correct data."""

    async def test_board_directive_has_text(self) -> None:
        directive = BoardDirective(text="deploy more capital")
        assert directive.text == "deploy more capital"

    async def test_input_submission_posts_directive(self) -> None:
        """Setting input value and pressing Enter posts a BoardDirective."""
        app = BoardChatApp()
        directives_received: list[BoardDirective] = []

        # Monkey-patch to capture posted messages
        original_post = BoardChat.post_message

        def capture_post(self_widget, message):
            if isinstance(message, BoardDirective):
                directives_received.append(message)
            return original_post(self_widget, message)

        BoardChat.post_message = capture_post  # type: ignore[assignment]
        try:
            async with app.run_test() as pilot:
                chat_input = app.query_one("#board-chat-input", Input)
                chat_input.focus()
                await pilot.pause()
                chat_input.value = "increase allocation"
                await pilot.press("enter")
                await pilot.pause()
                assert len(directives_received) >= 1
                assert directives_received[0].text == "increase allocation"
        finally:
            BoardChat.post_message = original_post  # type: ignore[assignment]

    async def test_input_cleared_after_submit(self) -> None:
        """Input field is cleared after submitting a message."""
        app = BoardChatApp()
        async with app.run_test() as pilot:
            chat_input = app.query_one("#board-chat-input", Input)
            chat_input.focus()
            await pilot.pause()
            chat_input.value = "test message"
            await pilot.press("enter")
            await pilot.pause()
            assert chat_input.value == ""
