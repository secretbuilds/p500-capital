"""Async wrapper around claude CLI. Uses Claude Max subscription."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

logger = logging.getLogger(__name__)

_CALL_TIMEOUT_SECONDS = 120.0


# ── Response dataclass ────────────────────────────────────────────


@dataclass(frozen=True)
class LLMResponse:
    """Immutable response from an LLM call."""

    content: str
    tool_calls: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    model: str = ""
    usage: MappingProxyType = field(  # type: ignore[type-arg]
        default_factory=lambda: MappingProxyType({})
    )


# ── Tool prompt builder ───────────────────────────────────────────


def _build_tool_prompt(tools: list[dict[str, Any]]) -> str:
    """Format tool definitions into a prompt section.

    Since ``claude -p`` does not support native tool_use schemas,
    we embed tool definitions in the system prompt and instruct
    the LLM to respond with structured JSON when it wants to call
    a tool.
    """
    lines = [
        "\n## Tool Calling Protocol",
        "You have access to the following tools. To call a tool, respond "
        "with a JSON object containing `tool_calls` — an array of objects "
        "with `name` (string) and `arguments` (object). You may also "
        "include a `content` field with your reasoning.\n",
        "Example response:",
        '```json',
        '{"content": "Checking portfolio...", "tool_calls": '
        '[{"name": "get_portfolio_summary", "arguments": {}}]}',
        '```\n',
        "If you do NOT need to call any tools, respond with plain text "
        "(no JSON wrapper needed).\n",
        "### Available Tools\n",
    ]

    for tool in tools:
        name = tool.get("name", "unknown")
        desc = tool.get("description", "")
        schema = tool.get("input_schema", {})
        props = schema.get("properties", {})
        required = schema.get("required", [])

        lines.append(f"**{name}** — {desc}")
        if props:
            lines.append("  Parameters:")
            for pname, pdef in props.items():
                ptype = pdef.get("type", "any")
                pdesc = pdef.get("description", "")
                req_marker = " (required)" if pname in required else ""
                lines.append(f"  - `{pname}` ({ptype}{req_marker}): {pdesc}")
        lines.append("")

    return "\n".join(lines)


# ── Response parser ───────────────────────────────────────────────


def _parse_response(raw_result: str) -> tuple[str, tuple[dict[str, Any], ...]]:
    """Parse LLM response text into (content, tool_calls).

    Handles three formats:
    1. Pure JSON with ``tool_calls`` key
    2. Markdown code block containing JSON with ``tool_calls``
    3. Plain text (no tool calls)
    """
    text = raw_result.strip()

    # Try direct JSON parse
    parsed = _try_parse_json(text)
    if parsed is not None:
        return _extract_from_parsed(parsed)

    # Try extracting JSON from markdown code block
    if "```" in text:
        start = text.find("```")
        block_start = text.find("\n", start)
        if block_start != -1:
            end = text.find("```", block_start)
            if end != -1:
                block = text[block_start:end].strip()
                parsed = _try_parse_json(block)
                if parsed is not None:
                    return _extract_from_parsed(parsed)

    # Plain text — no tool calls
    return text, ()


def _try_parse_json(text: str) -> dict | None:
    """Attempt to parse text as JSON dict. Returns None on failure."""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except (json.JSONDecodeError, ValueError):
        pass
    return None


def _extract_from_parsed(
    parsed: dict,
) -> tuple[str, tuple[dict[str, Any], ...]]:
    """Extract content and tool_calls from a parsed JSON dict."""
    content = parsed.get("content", "")
    raw_calls = parsed.get("tool_calls", [])

    tool_calls: list[dict[str, Any]] = []
    for call in raw_calls:
        if isinstance(call, dict) and "name" in call:
            tool_calls.append({
                "name": call["name"],
                "arguments": call.get("arguments", {}),
            })

    return content, tuple(tool_calls)


# ── LLMClient ─────────────────────────────────────────────────────


class LLMClient:
    """Async wrapper around ``claude -p`` subprocess calls.

    Uses Claude Max subscription via the logged-in claude CLI.
    No API key needed.
    """

    def __init__(self, model: str = "claude-sonnet-4-20250514") -> None:
        self._model = model

    async def call(
        self,
        system_prompt: str,
        user_message: str,
        tools: list[dict[str, Any]] | None = None,
        output_format: str = "json",
        max_turns: int = 1,
    ) -> LLMResponse:
        """Call the LLM via ``claude -p`` subprocess.

        Args:
            system_prompt: System prompt for the LLM.
            user_message: User message content.
            tools: Tool definitions for function calling.
            output_format: CLI output format (json, text).
            max_turns: Maximum conversation turns for the CLI.

        Returns:
            LLMResponse with content, tool_calls, model, and usage.

        Raises:
            RuntimeError: If the CLI call fails or times out.
        """
        full_system = system_prompt
        if tools:
            full_system = system_prompt + "\n" + _build_tool_prompt(tools)

        cmd = [
            "claude",
            "-p",
            "--output-format", output_format,
            "--model", self._model,
            "--max-turns", str(max_turns),
            "--system-prompt", full_system,
        ]

        logger.debug(
            "LLM call: model=%s, system_len=%d, user_len=%d, tools=%d",
            self._model,
            len(full_system),
            len(user_message),
            len(tools) if tools else 0,
        )

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(input=user_message.encode("utf-8")),
                timeout=_CALL_TIMEOUT_SECONDS,
            )

        except FileNotFoundError:
            raise RuntimeError(
                "claude CLI not found. "
                "Install it: npm install -g @anthropic-ai/claude-code"
            )
        except asyncio.TimeoutError:
            logger.error(
                "LLM call timed out after %.0fs", _CALL_TIMEOUT_SECONDS
            )
            raise RuntimeError(
                f"LLM call timed out after {_CALL_TIMEOUT_SECONDS}s"
            )

        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

        if process.returncode != 0:
            logger.error(
                "claude CLI exited %d: %s", process.returncode, stderr
            )
            raise RuntimeError(
                f"claude CLI exited with code {process.returncode}: "
                f"{stderr[:500]}"
            )

        if not stdout:
            raise RuntimeError("claude CLI returned empty output")

        result_text, model_name, usage_dict = _parse_cli_output(
            stdout, output_format
        )

        content, tool_calls = _parse_response(result_text)

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            model=model_name,
            usage=MappingProxyType(usage_dict),
        )


# ── CLI output parser ─────────────────────────────────────────────


def _parse_cli_output(
    stdout: str, output_format: str
) -> tuple[str, str, dict]:
    """Parse the claude CLI JSON envelope.

    The CLI returns::

        {"type":"result","subtype":"success",
         "result":"...","model":"...","usage":{...}}

    Returns:
        (result_text, model_name, usage_dict)
    """
    if output_format != "json":
        return stdout, "", {}

    try:
        envelope = json.loads(stdout)
    except json.JSONDecodeError:
        logger.warning("CLI output is not valid JSON, treating as plain text")
        return stdout, "", {}

    if not isinstance(envelope, dict):
        return stdout, "", {}

    result_text = envelope.get("result", "")
    model_name = envelope.get("model", "")
    usage_raw = envelope.get("usage", {})
    usage_dict = dict(usage_raw) if isinstance(usage_raw, dict) else {}

    subtype = envelope.get("subtype", "")
    if subtype == "error":
        error_msg = envelope.get("error", result_text or "Unknown CLI error")
        raise RuntimeError(f"claude CLI error: {error_msg}")

    return result_text, model_name, usage_dict
