"""Tests for p500.llm.client — parsing and prompt building."""

from __future__ import annotations

import json

import pytest

from p500.llm.client import (
    LLMResponse,
    _build_tool_prompt,
    _extract_from_parsed,
    _parse_cli_output,
    _parse_response,
    _try_parse_json,
)


# ── _try_parse_json ───────────────────────────────────────────────


class TestTryParseJson:
    def test_valid_dict(self) -> None:
        assert _try_parse_json('{"a": 1}') == {"a": 1}

    def test_valid_nested(self) -> None:
        result = _try_parse_json('{"content": "hi", "tool_calls": []}')
        assert result == {"content": "hi", "tool_calls": []}

    def test_array_returns_none(self) -> None:
        assert _try_parse_json("[1, 2]") is None

    def test_invalid_json_returns_none(self) -> None:
        assert _try_parse_json("not json at all") is None

    def test_empty_string_returns_none(self) -> None:
        assert _try_parse_json("") is None


# ── _extract_from_parsed ──────────────────────────────────────────


class TestExtractFromParsed:
    def test_content_and_tools(self) -> None:
        parsed = {
            "content": "Checking portfolio",
            "tool_calls": [
                {"name": "get_portfolio_summary", "arguments": {}},
                {"name": "get_market_conditions", "arguments": {"ticker": "TSLA"}},
            ],
        }
        content, calls = _extract_from_parsed(parsed)
        assert content == "Checking portfolio"
        assert len(calls) == 2
        assert calls[0]["name"] == "get_portfolio_summary"
        assert calls[1]["arguments"] == {"ticker": "TSLA"}

    def test_no_tool_calls(self) -> None:
        content, calls = _extract_from_parsed({"content": "All good"})
        assert content == "All good"
        assert calls == ()

    def test_empty_dict(self) -> None:
        content, calls = _extract_from_parsed({})
        assert content == ""
        assert calls == ()

    def test_malformed_tool_call_skipped(self) -> None:
        parsed = {
            "content": "x",
            "tool_calls": [
                {"not_name": "bad"},
                {"name": "good", "arguments": {"a": 1}},
            ],
        }
        _, calls = _extract_from_parsed(parsed)
        assert len(calls) == 1
        assert calls[0]["name"] == "good"


# ── _parse_response ───────────────────────────────────────────────


class TestParseResponse:
    def test_plain_text(self) -> None:
        content, calls = _parse_response("Just a plain text response")
        assert content == "Just a plain text response"
        assert calls == ()

    def test_json_with_tool_calls(self) -> None:
        resp = json.dumps({
            "content": "Spawning trader",
            "tool_calls": [{"name": "spawn_trader", "arguments": {"ticker": "AAPL"}}],
        })
        content, calls = _parse_response(resp)
        assert content == "Spawning trader"
        assert len(calls) == 1
        assert calls[0]["name"] == "spawn_trader"

    def test_json_in_code_block(self) -> None:
        resp = (
            "Here is my decision:\n"
            "```json\n"
            '{"content": "Done", "tool_calls": [{"name": "get_portfolio_summary", "arguments": {}}]}\n'
            "```\n"
            "That should work."
        )
        content, calls = _parse_response(resp)
        assert content == "Done"
        assert len(calls) == 1

    def test_json_no_tool_calls_key(self) -> None:
        resp = json.dumps({"content": "All clear, no actions needed"})
        content, calls = _parse_response(resp)
        assert content == "All clear, no actions needed"
        assert calls == ()


# ── _parse_cli_output ─────────────────────────────────────────────


class TestParseCliOutput:
    def test_success_envelope(self) -> None:
        envelope = json.dumps({
            "type": "result",
            "subtype": "success",
            "result": "Hello from Claude",
            "model": "claude-sonnet-4-20250514",
            "usage": {"input_tokens": 100, "output_tokens": 50},
        })
        text, model, usage = _parse_cli_output(envelope, "json")
        assert text == "Hello from Claude"
        assert model == "claude-sonnet-4-20250514"
        assert usage["input_tokens"] == 100

    def test_error_envelope_raises(self) -> None:
        envelope = json.dumps({
            "type": "result",
            "subtype": "error",
            "error": "rate limited",
            "result": "",
        })
        with pytest.raises(RuntimeError, match="rate limited"):
            _parse_cli_output(envelope, "json")

    def test_non_json_format(self) -> None:
        text, model, usage = _parse_cli_output("raw text output", "text")
        assert text == "raw text output"
        assert model == ""
        assert usage == {}

    def test_invalid_json_fallback(self) -> None:
        text, model, usage = _parse_cli_output("not json", "json")
        assert text == "not json"
        assert model == ""


# ── _build_tool_prompt ────────────────────────────────────────────


class TestBuildToolPrompt:
    def test_includes_tool_names(self) -> None:
        tools = [
            {
                "name": "spawn_trader",
                "description": "Spawn a new trader",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "ticker": {"type": "string", "description": "Stock ticker"},
                    },
                    "required": ["ticker"],
                },
            },
        ]
        prompt = _build_tool_prompt(tools)
        assert "spawn_trader" in prompt
        assert "Spawn a new trader" in prompt
        assert "`ticker`" in prompt
        assert "(required)" in prompt

    def test_empty_tools(self) -> None:
        prompt = _build_tool_prompt([])
        assert "Tool Calling Protocol" in prompt
        assert "Available Tools" in prompt


# ── LLMResponse immutability ──────────────────────────────────────


class TestLLMResponse:
    def test_frozen(self) -> None:
        resp = LLMResponse(content="test", tool_calls=())
        with pytest.raises(AttributeError):
            resp.content = "changed"  # type: ignore[misc]

    def test_defaults(self) -> None:
        resp = LLMResponse(content="ok")
        assert resp.tool_calls == ()
        assert resp.model == ""
        assert dict(resp.usage) == {}
