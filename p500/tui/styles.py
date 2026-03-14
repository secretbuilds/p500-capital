"""Tokyo Night color scheme constants for P500 Capital TUI."""

from __future__ import annotations

# ── Background ──────────────────────────────────────────────────────
BG_DARK = "#1a1b26"
BG_LIGHTER = "#24283b"

# ── Text ────────────────────────────────────────────────────────────
FG_DEFAULT = "#a9b1d6"
FG_BRIGHT = "#c0caf5"

# ── Accent Colors ──────────────────────────────────────────────────
DIRECTOR_PURPLE = "#bb9af7"
TRADER_BLUE = "#7aa2f7"
PNL_GREEN = "#9ece6a"
PNL_RED = "#f7768e"
WARNING_YELLOW = "#e0af68"

# ── Status Indicators ──────────────────────────────────────────────
STATUS_ACTIVE = "#9ece6a"
STATUS_DEGRADED = "#e0af68"
STATUS_HALTED = "#f7768e"

# ── All color constants for validation ─────────────────────────────
ALL_COLORS: tuple[str, ...] = (
    BG_DARK,
    BG_LIGHTER,
    FG_DEFAULT,
    FG_BRIGHT,
    DIRECTOR_PURPLE,
    TRADER_BLUE,
    PNL_GREEN,
    PNL_RED,
    WARNING_YELLOW,
    STATUS_ACTIVE,
    STATUS_DEGRADED,
    STATUS_HALTED,
)

# ── Inline Textual CSS (Tokyo Night theme) ─────────────────────────
P500_CSS = """
Screen {
    background: #1a1b26;
    color: #a9b1d6;
}

/* ── Header ─────────────────────────────────────────────────── */
#p500-header {
    dock: top;
    height: 1;
    background: #24283b;
    color: #c0caf5;
    content-align: center middle;
}

#p500-header .header-title {
    color: #bb9af7;
    text-style: bold;
}

#p500-header .header-status {
    color: #9ece6a;
    dock: right;
}

/* ── Footer ─────────────────────────────────────────────────── */
#p500-footer {
    dock: bottom;
    height: 1;
    background: #24283b;
    color: #a9b1d6;
}

#p500-footer .footer-key {
    color: #7aa2f7;
    text-style: bold;
}

/* ── Body (3-column layout) ─────────────────────────────────── */
#body {
    layout: horizontal;
    height: 1fr;
}

#sidebar-left {
    width: 1fr;
    min-width: 16;
    max-width: 30;
    background: #24283b;
    border-right: solid #a9b1d6 30%;
}

#center-panel {
    width: 3fr;
    background: #1a1b26;
}

#sidebar-right {
    width: 1fr;
    min-width: 16;
    max-width: 30;
    background: #24283b;
    border-left: solid #a9b1d6 30%;
}

/* ── Board Chat ─────────────────────────────────────────────── */
#board-chat {
    dock: bottom;
    height: 3;
    background: #24283b;
    border-top: solid #a9b1d6 30%;
}

#board-chat-input {
    background: #1a1b26;
    color: #c0caf5;
    border: solid #bb9af7;
}

/* ── TabbedContent ──────────────────────────────────────────── */
TabbedContent {
    background: #1a1b26;
}

TabPane {
    background: #1a1b26;
    padding: 1;
}

Tab {
    color: #a9b1d6;
}

Tab.-active {
    color: #c0caf5;
    text-style: bold;
}

Underline {
    color: #bb9af7;
}

/* ── Placeholder styling ────────────────────────────────────── */
.placeholder-widget {
    background: #24283b;
    color: #a9b1d6;
    border: dashed #a9b1d6 30%;
    content-align: center middle;
    height: 100%;
}
"""
