"""Tests for Director context builder and system prompts."""

from __future__ import annotations

import pytest

from p500.director.context import (
    MAX_CONTEXT_TOKENS,
    build_context,
    estimate_tokens,
    truncate_context,
)
from p500.llm.prompts import DIRECTOR_SYSTEM_PROMPT, TRADER_JOURNAL_PROMPT


# ── Fixtures ────────────────────────────────────────────────────


@pytest.fixture()
def sample_portfolio() -> dict:
    return {
        "total_equity": 10_000.0,
        "deployment_pct": 0.35,
        "reserve_pct": 0.65,
        "heat_zone": "GREEN",
        "realized_pnl": 250.0,
        "active_traders": 3,
        "drawdown_pct": 0.02,
    }


@pytest.fixture()
def sample_market() -> dict:
    return {
        "vix": 18.5,
        "active_tickers": ["AAPL", "TSLA", "NVDA"],
        "latest_prices": {"AAPL": 185.50, "TSLA": 245.00, "NVDA": 890.25},
    }


@pytest.fixture()
def sample_reports() -> list[dict]:
    return [
        {
            "trader_id": "momentum_alpha",
            "report_type": "cycle_complete",
            "details": {"trades": 3, "pnl": 120.0, "win_rate": 0.67},
            "timestamp": "2026-03-14T10:00:00Z",
        },
        {
            "trader_id": "mean_revert_beta",
            "report_type": "trade_executed",
            "details": {"ticker": "TSLA", "side": "buy", "amount": 200.0},
            "timestamp": "2026-03-14T10:05:00Z",
        },
    ]


@pytest.fixture()
def sample_memories() -> list[str]:
    return [
        "AAPL tends to gap up after earnings and fade by noon.",
        "VIX above 25 correlates with mean-reversion outperformance.",
    ]


@pytest.fixture()
def sample_directives() -> list:
    return ["Reduce TSLA exposure — earnings risk this week."]


@pytest.fixture()
def sample_massive() -> dict:
    return {
        "AAPL": {
            "gap_pct": 1.5,
            "rsi_14": 55.3,
            "sma_50": 182.00,
            "sma_200": 175.50,
            "sma_crossover": True,
            "news_headlines": [
                "Apple announces new AI features",
                "AAPL hits 52-week high",
            ],
        },
    }


# ── build_context: basic structure ──────────────────────────────


class TestBuildContextStructure:
    def test_returns_list_of_dicts(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_market: dict,
        sample_memories: list[str],
        sample_directives: list,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            sample_market,
            sample_memories,
            sample_directives,
        )
        assert isinstance(result, list)
        assert len(result) >= 1
        for msg in result:
            assert isinstance(msg, dict)
            assert "role" in msg
            assert "content" in msg

    def test_role_is_user(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_market: dict,
        sample_memories: list[str],
        sample_directives: list,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            sample_market,
            sample_memories,
            sample_directives,
        )
        assert result[0]["role"] == "user"

    def test_content_is_string(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_market: dict,
        sample_memories: list[str],
        sample_directives: list,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            sample_market,
            sample_memories,
            sample_directives,
        )
        assert isinstance(result[0]["content"], str)
        assert len(result[0]["content"]) > 0


# ── build_context: market data delimiters ───────────────────────


class TestMarketDataDelimiters:
    def test_market_data_wrapped_in_delimiters(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_market: dict,
        sample_memories: list[str],
        sample_directives: list,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            sample_market,
            sample_memories,
            sample_directives,
        )
        content = result[0]["content"]
        assert "[MARKET_DATA_START]" in content
        assert "[MARKET_DATA_END]" in content

    def test_market_delimiters_present_even_with_empty_market(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_memories: list[str],
        sample_directives: list,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            {},
            sample_memories,
            sample_directives,
        )
        content = result[0]["content"]
        assert "[MARKET_DATA_START]" in content
        assert "[MARKET_DATA_END]" in content

    def test_massive_data_wrapped_in_delimiters(
        self,
        sample_reports: list,
        sample_portfolio: dict,
        sample_market: dict,
        sample_memories: list[str],
        sample_directives: list,
        sample_massive: dict,
    ) -> None:
        result = build_context(
            sample_reports,
            sample_portfolio,
            sample_market,
            sample_memories,
            sample_directives,
            massive_data=sample_massive,
        )
        content = result[0]["content"]
        # Two sets of delimiters: one for market, one for massive
        assert content.count("[MARKET_DATA_START]") == 2
        assert content.count("[MARKET_DATA_END]") == 2


# ── build_context: empty inputs ─────────────────────────────────


class TestBuildContextEmpty:
    def test_empty_inputs_produce_valid_context(self) -> None:
        result = build_context(
            reports=[],
            portfolio_summary={},
            market_conditions={},
            memories=[],
            human_directives=[],
        )
        assert isinstance(result, list)
        assert len(result) >= 1
        assert result[0]["role"] == "user"
        assert isinstance(result[0]["content"], str)
        assert len(result[0]["content"]) > 0

    def test_empty_context_has_portfolio_section(self) -> None:
        result = build_context([], {}, {}, [], [])
        content = result[0]["content"]
        assert "Portfolio Summary" in content

    def test_empty_context_has_market_section(self) -> None:
        result = build_context([], {}, {}, [], [])
        content = result[0]["content"]
        assert "Market Conditions" in content

    def test_empty_context_has_reports_section(self) -> None:
        result = build_context([], {}, {}, [], [])
        content = result[0]["content"]
        assert "Trader Reports" in content

    def test_empty_context_has_memories_section(self) -> None:
        result = build_context([], {}, {}, [], [])
        content = result[0]["content"]
        assert "Relevant Memories" in content

    def test_no_directives_section_when_empty(self) -> None:
        result = build_context([], {}, {}, [], [])
        content = result[0]["content"]
        assert "Board Directives" not in content


# ── build_context: content sections ─────────────────────────────


class TestBuildContextContent:
    def test_portfolio_data_included(
        self, sample_portfolio: dict
    ) -> None:
        result = build_context([], sample_portfolio, {}, [], [])
        content = result[0]["content"]
        assert "$10,000.00" in content
        assert "GREEN" in content
        assert "$250.00" in content

    def test_market_data_included(self, sample_market: dict) -> None:
        result = build_context([], {}, sample_market, [], [])
        content = result[0]["content"]
        assert "18.50" in content
        assert "AAPL" in content
        assert "TSLA" in content
        assert "NVDA" in content

    def test_trader_reports_included(
        self, sample_reports: list
    ) -> None:
        result = build_context(sample_reports, {}, {}, [], [])
        content = result[0]["content"]
        assert "momentum_alpha" in content
        assert "mean_revert_beta" in content

    def test_memories_included(self, sample_memories: list[str]) -> None:
        result = build_context([], {}, {}, sample_memories, [])
        content = result[0]["content"]
        assert "AAPL tends to gap up" in content
        assert "VIX above 25" in content

    def test_directives_included(
        self, sample_directives: list
    ) -> None:
        result = build_context([], {}, {}, [], sample_directives)
        content = result[0]["content"]
        assert "Board Directives" in content
        assert "Reduce TSLA exposure" in content

    def test_massive_data_included(
        self, sample_massive: dict
    ) -> None:
        result = build_context([], {}, {}, [], [], massive_data=sample_massive)
        content = result[0]["content"]
        assert "Massive.com" in content
        assert "AAPL" in content
        assert "+1.50%" in content
        assert "55.3" in content
        assert "BULLISH" in content
        assert "Apple announces new AI features" in content

    def test_no_massive_section_when_none(self) -> None:
        result = build_context([], {}, {}, [], [], massive_data=None)
        content = result[0]["content"]
        assert "Massive.com" not in content

    def test_no_massive_section_when_empty_dict(self) -> None:
        result = build_context([], {}, {}, [], [], massive_data={})
        content = result[0]["content"]
        assert "Massive.com" not in content

    def test_dict_directives_handled(self) -> None:
        directives = [{"text": "Halt all TSLA trades", "priority": "high"}]
        result = build_context([], {}, {}, [], directives)
        content = result[0]["content"]
        assert "Halt all TSLA trades" in content


# ── estimate_tokens ─────────────────────────────────────────────


class TestEstimateTokens:
    def test_empty_string_returns_zero(self) -> None:
        assert estimate_tokens("") == 0

    def test_four_chars_returns_one(self) -> None:
        assert estimate_tokens("abcd") == 1

    def test_seven_chars_returns_one(self) -> None:
        # 7 // 4 = 1
        assert estimate_tokens("abcdefg") == 1

    def test_eight_chars_returns_two(self) -> None:
        assert estimate_tokens("abcdefgh") == 2

    def test_reasonable_estimate_for_paragraph(self) -> None:
        # A typical English paragraph ~500 chars should be ~125 tokens
        text = "a" * 500
        result = estimate_tokens(text)
        assert 100 <= result <= 150

    def test_large_text_proportional(self) -> None:
        text = "x" * 480_000  # ~120K tokens
        result = estimate_tokens(text)
        assert result == 120_000


# ── truncate_context ────────────────────────────────────────────


class TestTruncateContext:
    def test_no_truncation_when_under_limit(self) -> None:
        messages = [{"role": "user", "content": "Short content"}]
        result = truncate_context(messages, MAX_CONTEXT_TOKENS)
        assert result[0]["content"] == "Short content"

    def test_returns_new_list(self) -> None:
        messages = [{"role": "user", "content": "test"}]
        result = truncate_context(messages, MAX_CONTEXT_TOKENS)
        assert result is not messages

    def test_truncation_removes_reports_first(self) -> None:
        """When context is too large, trader reports are truncated first."""
        # Build a context with large reports
        large_reports = [
            {
                "trader_id": f"trader_{i}",
                "report_type": "cycle_complete",
                "details": {"data": "x" * 10_000},
                "timestamp": f"2026-03-14T{i:02d}:00:00Z",
            }
            for i in range(50)
        ]
        result = build_context(
            large_reports,
            {"total_equity": 10_000.0, "deployment_pct": 0.3},
            {"vix": 18.5},
            ["memory 1", "memory 2"],
            ["directive 1"],
        )
        content = result[0]["content"]
        # Portfolio and market data should still be present
        assert "Portfolio Summary" in content
        assert "Market Conditions" in content

    def test_truncation_preserves_directives(self) -> None:
        """Board directives are never truncated."""
        large_reports = [
            {
                "trader_id": f"trader_{i}",
                "report_type": "cycle_complete",
                "details": {"data": "x" * 10_000},
                "timestamp": f"2026-03-14T{i:02d}:00:00Z",
            }
            for i in range(50)
        ]
        result = build_context(
            large_reports,
            {"total_equity": 10_000.0},
            {},
            [],
            ["CRITICAL: Stop all trading immediately"],
        )
        content = result[0]["content"]
        assert "CRITICAL: Stop all trading immediately" in content

    def test_empty_messages_returns_empty(self) -> None:
        result = truncate_context([], 1000)
        assert result == []


# ── build_context: immutability ─────────────────────────────────


class TestBuildContextImmutability:
    def test_does_not_mutate_reports(self, sample_reports: list) -> None:
        original_len = len(sample_reports)
        original_first = dict(sample_reports[0])
        build_context(sample_reports, {}, {}, [], [])
        assert len(sample_reports) == original_len
        assert sample_reports[0] == original_first

    def test_does_not_mutate_portfolio(self, sample_portfolio: dict) -> None:
        original = dict(sample_portfolio)
        build_context([], sample_portfolio, {}, [], [])
        assert sample_portfolio == original

    def test_does_not_mutate_memories(self, sample_memories: list[str]) -> None:
        original = list(sample_memories)
        build_context([], {}, {}, sample_memories, [])
        assert sample_memories == original


# ── System prompts ──────────────────────────────────────────────


class TestSystemPrompts:
    def test_director_prompt_is_string(self) -> None:
        assert isinstance(DIRECTOR_SYSTEM_PROMPT, str)
        assert len(DIRECTOR_SYSTEM_PROMPT) > 100

    def test_director_prompt_mentions_role(self) -> None:
        assert "Director" in DIRECTOR_SYSTEM_PROMPT
        assert "P500 Capital" in DIRECTOR_SYSTEM_PROMPT

    def test_director_prompt_lists_tools(self) -> None:
        tools = [
            "spawn_trader",
            "kill_trader",
            "pause_trader",
            "resume_trader",
            "adjust_trader",
            "allocate_capital",
            "get_portfolio_summary",
            "get_trader_performance",
            "get_market_conditions",
            "read_knowledge",
            "write_knowledge",
            "query_trades",
        ]
        for tool in tools:
            assert tool in DIRECTOR_SYSTEM_PROMPT, f"Missing tool: {tool}"

    def test_director_prompt_mentions_risk_limits(self) -> None:
        assert "40%" in DIRECTOR_SYSTEM_PROMPT
        assert "60%" in DIRECTOR_SYSTEM_PROMPT
        assert "5%" in DIRECTOR_SYSTEM_PROMPT
        assert "8 trader" in DIRECTOR_SYSTEM_PROMPT

    def test_director_prompt_mentions_decision_modes(self) -> None:
        assert "Monitoring Pulse" in DIRECTOR_SYSTEM_PROMPT
        assert "Strategic Review" in DIRECTOR_SYSTEM_PROMPT
        assert "Emergency Override" in DIRECTOR_SYSTEM_PROMPT

    def test_trader_journal_prompt_is_string(self) -> None:
        assert isinstance(TRADER_JOURNAL_PROMPT, str)
        assert len(TRADER_JOURNAL_PROMPT) > 20

    def test_trader_journal_prompt_mentions_trade(self) -> None:
        assert "trade" in TRADER_JOURNAL_PROMPT.lower()
        assert "P&L" in TRADER_JOURNAL_PROMPT
