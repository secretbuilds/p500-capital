"""Tests for P500Header and P500Footer widgets."""

from __future__ import annotations

import pytest

from textual.app import App, ComposeResult
from textual.widgets import Static

from p500.tui.header import P500Header
from p500.tui.footer import P500Footer
from p500.tui.events import SystemStatusChange
from p500.tui.styles import STATUS_ACTIVE, STATUS_DEGRADED, STATUS_HALTED


# ── Helpers ────────────────────────────────────────────────────────


def _get_markup(widget: Static) -> str:
    """Extract the raw markup string from a Static widget."""
    return str(widget._Static__content)  # type: ignore[attr-defined]


# ── Header test app ───────────────────────────────────────────────


class HeaderApp(App[None]):
    """Minimal app hosting an P500Header for testing."""

    CSS = "Screen { background: #1a1b26; }"

    def compose(self) -> ComposeResult:
        yield P500Header(id="p500-header")


# ── Footer test app ───────────────────────────────────────────────


class FooterApp(App[None]):
    """Minimal app hosting an P500Footer for testing."""

    CSS = "Screen { background: #1a1b26; }"

    def compose(self) -> ComposeResult:
        yield P500Footer(id="p500-footer")


# ── Header mount tests ───────────────────────────────────────────


@pytest.mark.asyncio
class TestHeaderMount:
    """P500Header mounts and shows default content."""

    async def test_mounts_without_error(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            assert widget is not None

    async def test_shows_firm_name(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            title = widget.query_one("#header-title", Static)
            markup = _get_markup(title)
            assert "P500 CAPITAL" in markup

    async def test_default_status_is_running(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            status = widget.query_one("#header-status", Static)
            markup = _get_markup(status)
            assert "RUNNING" in markup

    async def test_default_vix_is_placeholder(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            vix = widget.query_one("#header-vix", Static)
            markup = _get_markup(vix)
            assert "VIX" in markup
            assert "--" in markup


# ── Header update_status tests ───────────────────────────────────


@pytest.mark.asyncio
class TestHeaderUpdateStatus:
    """update_status changes the displayed status text and color."""

    async def test_update_to_running(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            widget.update_status("RUNNING")
            status = widget.query_one("#header-status", Static)
            markup = _get_markup(status)
            assert "RUNNING" in markup
            assert STATUS_ACTIVE in markup

    async def test_update_to_degraded(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            widget.update_status("DEGRADED")
            status = widget.query_one("#header-status", Static)
            markup = _get_markup(status)
            assert "DEGRADED" in markup
            assert STATUS_DEGRADED in markup

    async def test_update_to_halted(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            widget.update_status("HALTED")
            status = widget.query_one("#header-status", Static)
            markup = _get_markup(status)
            assert "HALTED" in markup
            assert STATUS_HALTED in markup


# ── Header update_vix tests ──────────────────────────────────────


@pytest.mark.asyncio
class TestHeaderUpdateVix:
    """update_vix changes the VIX display."""

    async def test_update_vix_value(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            widget.update_vix(18.5)
            vix = widget.query_one("#header-vix", Static)
            markup = _get_markup(vix)
            assert "18.5" in markup

    async def test_update_vix_different_value(self) -> None:
        app = HeaderApp()
        async with app.run_test():
            widget = app.query_one("#p500-header", P500Header)
            widget.update_vix(32.1)
            vix = widget.query_one("#header-vix", Static)
            markup = _get_markup(vix)
            assert "32.1" in markup


# ── Header SystemStatusChange event handling ─────────────────────


@pytest.mark.asyncio
class TestHeaderSystemStatusChange:
    """P500Header responds to SystemStatusChange events."""

    async def test_responds_to_status_change(self) -> None:
        app = HeaderApp()
        async with app.run_test() as pilot:
            widget = app.query_one("#p500-header", P500Header)
            widget.post_message(SystemStatusChange(status="DEGRADED", reason="API down"))
            await pilot.pause()
            status = widget.query_one("#header-status", Static)
            markup = _get_markup(status)
            assert "DEGRADED" in markup
            assert STATUS_DEGRADED in markup


# ── Footer mount tests ───────────────────────────────────────────


@pytest.mark.asyncio
class TestFooterMount:
    """P500Footer mounts and shows key binding text."""

    async def test_mounts_without_error(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            assert widget is not None

    async def test_shows_key_binding_text(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            bindings = widget.query_one("#footer-bindings", Static)
            markup = _get_markup(bindings)
            assert "F1" in markup
            assert "Help" in markup

    async def test_contains_f2_binding(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            bindings = widget.query_one("#footer-bindings", Static)
            markup = _get_markup(bindings)
            assert "F2" in markup
            assert "Traders" in markup

    async def test_contains_f5_binding(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            bindings = widget.query_one("#footer-bindings", Static)
            markup = _get_markup(bindings)
            assert "F5" in markup
            assert "Halt" in markup

    async def test_contains_ctrl_b_binding(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            bindings = widget.query_one("#footer-bindings", Static)
            markup = _get_markup(bindings)
            assert "Ctrl+B" in markup
            assert "Chat" in markup

    async def test_contains_esc_binding(self) -> None:
        app = FooterApp()
        async with app.run_test():
            widget = app.query_one("#p500-footer", P500Footer)
            bindings = widget.query_one("#footer-bindings", Static)
            markup = _get_markup(bindings)
            assert "ESC" in markup
            assert "Quit" in markup
