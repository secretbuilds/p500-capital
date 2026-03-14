"""ContextBuilder: assembles LLM context from state.

Builds the message array for the Director's decision cycle,
structured for ``claude -p`` CLI input. All functions are pure —
they return new data structures without mutating inputs.
"""

from __future__ import annotations

from typing import Final

# ── Constants ───────────────────────────────────────────────────

MAX_CONTEXT_TOKENS: Final[int] = 120_000
_CHARS_PER_TOKEN: Final[int] = 4

# Delimiters for prompt injection defense around external market data
_MARKET_DATA_START: Final[str] = "[MARKET_DATA_START]"
_MARKET_DATA_END: Final[str] = "[MARKET_DATA_END]"


# ── Token estimation ───────────────────────────────────────────


def estimate_tokens(text: str) -> int:
    """Rough token estimate: len(text) / 4.

    This is a fast heuristic. Real tokenization varies by model,
    but ~4 chars/token is a reasonable average for English text.
    """
    return len(text) // _CHARS_PER_TOKEN


# ── Section builders (pure functions) ──────────────────────────


def _build_portfolio_section(portfolio_summary: dict) -> str:
    """Format portfolio summary into a readable text block."""
    if not portfolio_summary:
        return "## Portfolio Summary\nNo portfolio data available."

    lines = ["## Portfolio Summary"]
    lines.append(f"- **Equity**: ${portfolio_summary.get('total_equity', 0):,.2f}")
    lines.append(f"- **Deployment**: {portfolio_summary.get('deployment_pct', 0):.1%}")
    lines.append(f"- **Reserve**: {portfolio_summary.get('reserve_pct', 0):.1%}")
    lines.append(f"- **Heat Zone**: {portfolio_summary.get('heat_zone', 'UNKNOWN')}")
    lines.append(f"- **Realized P&L**: ${portfolio_summary.get('realized_pnl', 0):,.2f}")

    active_traders = portfolio_summary.get("active_traders", 0)
    lines.append(f"- **Active Traders**: {active_traders}/8")

    drawdown = portfolio_summary.get("drawdown_pct", 0)
    if drawdown > 0:
        lines.append(f"- **Drawdown**: {drawdown:.1%}")

    return "\n".join(lines)


def _build_market_section(market_conditions: dict) -> str:
    """Format market conditions with injection-defense delimiters."""
    if not market_conditions:
        return (
            f"{_MARKET_DATA_START}\n"
            "## Market Conditions\n"
            "No market data available.\n"
            f"{_MARKET_DATA_END}"
        )

    lines = [_MARKET_DATA_START, "## Market Conditions"]

    vix = market_conditions.get("vix")
    if vix is not None:
        lines.append(f"- **VIX**: {vix:.2f}")

    active_tickers = market_conditions.get("active_tickers", [])
    if active_tickers:
        lines.append(f"- **Active Tickers**: {', '.join(active_tickers)}")

    prices = market_conditions.get("latest_prices", {})
    if prices:
        lines.append("- **Latest Prices**:")
        for ticker, price in prices.items():
            lines.append(f"  - {ticker}: ${price:,.2f}")

    lines.append(_MARKET_DATA_END)
    return "\n".join(lines)


def _build_massive_section(massive_data: dict) -> str:
    """Format Massive.com (Polygon) data with injection-defense delimiters."""
    if not massive_data:
        return ""

    lines = [_MARKET_DATA_START, "## Massive.com Data"]

    for ticker, data in massive_data.items():
        lines.append(f"\n### {ticker}")

        gap_pct = data.get("gap_pct")
        if gap_pct is not None:
            lines.append(f"- **Pre-Market Gap**: {gap_pct:+.2f}%")

        rsi = data.get("rsi_14")
        if rsi is not None:
            lines.append(f"- **RSI(14)**: {rsi:.1f}")

        sma_50 = data.get("sma_50")
        sma_200 = data.get("sma_200")
        if sma_50 is not None:
            lines.append(f"- **SMA(50)**: ${sma_50:,.2f}")
        if sma_200 is not None:
            lines.append(f"- **SMA(200)**: ${sma_200:,.2f}")

        crossover = data.get("sma_crossover")
        if crossover is not None:
            label = "BULLISH" if crossover else "BEARISH"
            lines.append(f"- **SMA Crossover**: {label}")

        headlines = data.get("news_headlines", [])
        if headlines:
            lines.append("- **News Headlines**:")
            for headline in headlines[:5]:
                lines.append(f"  - {headline}")

    lines.append(_MARKET_DATA_END)
    return "\n".join(lines)


def _build_reports_section(reports: list) -> str:
    """Format trader reports into a summarized text block."""
    if not reports:
        return "## Trader Reports\nNo trader reports this cycle."

    lines = ["## Trader Reports"]
    for report in reports:
        trader_id = report.get("trader_id", "unknown")
        report_type = report.get("report_type", "unknown")
        details = report.get("details", {})
        timestamp = report.get("timestamp", "")

        lines.append(f"\n### {trader_id} ({report_type})")
        if timestamp:
            lines.append(f"- **Time**: {timestamp}")
        for key, value in details.items():
            lines.append(f"- **{key}**: {value}")

    return "\n".join(lines)


def _build_memories_section(memories: list[str]) -> str:
    """Format knowledge graph memories."""
    if not memories:
        return "## Relevant Memories\nNo relevant memories found."

    lines = ["## Relevant Memories"]
    for memory in memories:
        lines.append(f"- {memory}")

    return "\n".join(lines)


def _build_directives_section(human_directives: list) -> str:
    """Format human directives from the Board."""
    if not human_directives:
        return ""

    lines = ["## Board Directives (PRIORITY)"]
    for directive in human_directives:
        if isinstance(directive, str):
            lines.append(f"- {directive}")
        elif isinstance(directive, dict):
            text = directive.get("text", str(directive))
            lines.append(f"- {text}")
        else:
            lines.append(f"- {directive}")

    return "\n".join(lines)


# ── Truncation ──────────────────────────────────────────────────


def truncate_context(
    messages: list[dict], max_tokens: int
) -> list[dict]:
    """Truncate context to fit within token budget.

    Strategy: remove content from the middle sections first —
    oldest trader reports, then memories. Portfolio summary,
    market data, and board directives are preserved (highest priority).

    Returns a new list of message dicts (original is not mutated).
    """
    total = sum(estimate_tokens(m.get("content", "")) for m in messages)
    if total <= max_tokens:
        return list(messages)

    # Rebuild: split the single user message content into sections
    # and selectively truncate
    if not messages:
        return []

    content = messages[0].get("content", "")
    sections = content.split("\n## ")

    # Identify sections by header prefix
    portfolio_sections: list[str] = []
    market_sections: list[str] = []
    report_sections: list[str] = []
    memory_sections: list[str] = []
    directive_sections: list[str] = []
    other_sections: list[str] = []

    for i, section in enumerate(sections):
        # Re-add the ## prefix that was split off (except for first chunk)
        full_section = section if i == 0 else f"## {section}"

        if "Portfolio Summary" in full_section:
            portfolio_sections.append(full_section)
        elif _MARKET_DATA_START in full_section or "Market Conditions" in full_section:
            market_sections.append(full_section)
        elif "Massive.com" in full_section:
            market_sections.append(full_section)
        elif "Trader Reports" in full_section:
            report_sections.append(full_section)
        elif "Relevant Memories" in full_section:
            memory_sections.append(full_section)
        elif "Board Directives" in full_section:
            directive_sections.append(full_section)
        else:
            other_sections.append(full_section)

    # Truncation priority: remove reports first, then memories
    # Try removing trader report detail progressively
    while estimate_tokens("\n".join(
        portfolio_sections + market_sections + report_sections
        + memory_sections + directive_sections + other_sections
    )) > max_tokens:
        # First: trim individual report entries (oldest first)
        if report_sections:
            # Replace with a truncated summary
            report_sections = [
                "## Trader Reports\n[Truncated — too many reports to fit in context]"
            ]
            continue

        # Second: trim memories
        if memory_sections:
            memory_sections = [
                "## Relevant Memories\n[Truncated — memories removed to fit context]"
            ]
            continue

        # Third: trim other sections
        if other_sections:
            other_sections = []
            continue

        # If still too large, we've done what we can
        break

    truncated_content = "\n\n".join(
        s for s in (
            portfolio_sections + market_sections + report_sections
            + memory_sections + directive_sections + other_sections
        ) if s
    )

    return [{"role": "user", "content": truncated_content}]


# ── Main context builder ───────────────────────────────────────


def build_context(
    reports: list,
    portfolio_summary: dict,
    market_conditions: dict,
    memories: list[str],
    human_directives: list,
    massive_data: dict | None = None,
) -> list[dict]:
    """Build the context message array for a Director decision cycle.

    Returns a list of message dicts suitable for ``claude -p`` CLI input.
    Each dict has ``role`` and ``content`` keys.

    Context is structured in priority order:
    1. Portfolio summary (equity, deployment %, reserve %, heat zone, P&L)
    2. Market conditions (VIX, active tickers, latest prices)
    3. Massive.com data if provided (pre-market gap %, RSI, SMA, news)
    4. Trader reports (summarized)
    5. Relevant knowledge graph memories
    6. Human directives from Board

    Market data is wrapped in [MARKET_DATA_START] / [MARKET_DATA_END]
    delimiters for prompt injection defense.

    Total context is truncated if estimate exceeds 120K tokens.

    Args:
        reports: List of trader report dicts.
        portfolio_summary: Portfolio state dict.
        market_conditions: Market data dict.
        memories: List of knowledge graph memory strings.
        human_directives: List of board directives.
        massive_data: Optional Massive.com / Polygon data dict keyed by ticker.

    Returns:
        List of message dicts: [{"role": "user", "content": "..."}]
    """
    sections: list[str] = []

    # 1. Portfolio summary
    sections.append(_build_portfolio_section(portfolio_summary))

    # 2. Market conditions
    sections.append(_build_market_section(market_conditions))

    # 3. Massive.com data (optional)
    massive_section = _build_massive_section(massive_data or {})
    if massive_section:
        sections.append(massive_section)

    # 4. Trader reports
    sections.append(_build_reports_section(reports))

    # 5. Knowledge graph memories
    sections.append(_build_memories_section(memories))

    # 6. Human directives
    directives_section = _build_directives_section(human_directives)
    if directives_section:
        sections.append(directives_section)

    content = "\n\n".join(sections)
    messages = [{"role": "user", "content": content}]

    # Truncate if over budget
    if estimate_tokens(content) > MAX_CONTEXT_TOKENS:
        messages = truncate_context(messages, MAX_CONTEXT_TOKENS)

    return messages
