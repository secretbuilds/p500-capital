"""Tests for UWClient fail-safe behavior, rate limiting, and parsing."""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import MagicMock, patch

import pytest

from p500.data.uw_client import NEUTRAL, UWClient


# ── No API key: always neutral, no HTTP call ─────────────────────────


@pytest.mark.asyncio
async def test_no_api_key_returns_neutral() -> None:
    """Client with no API key returns neutral without any HTTP call."""
    client = UWClient(api_key=None)
    result = await client.get_flow_sentiment("AAPL")
    assert result == NEUTRAL


@pytest.mark.asyncio
async def test_empty_api_key_returns_neutral() -> None:
    """Client with empty string API key returns neutral."""
    client = UWClient(api_key="")
    result = await client.get_flow_sentiment("AAPL")
    assert result == NEUTRAL


@pytest.mark.asyncio
async def test_no_api_key_skips_http_call() -> None:
    """Verify no HTTP request is made when api_key is None."""
    client = UWClient(api_key=None)
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        await client.get_flow_sentiment("AAPL")
        mock_urlopen.assert_not_called()


# ── Fail-safe: HTTP errors return neutral ────────────────────────────


@pytest.mark.asyncio
async def test_http_error_returns_neutral() -> None:
    """Failed HTTP request returns neutral sentinel."""
    client = UWClient(api_key="test-key")
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = OSError("Connection refused")
        result = await client.get_flow_sentiment("AAPL")
    assert result == NEUTRAL


@pytest.mark.asyncio
async def test_invalid_json_returns_neutral() -> None:
    """Unparseable response returns neutral sentinel."""
    client = UWClient(api_key="test-key")
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_response = MagicMock()
        mock_response.read.return_value = b"not valid json"
        mock_urlopen.return_value = mock_response
        result = await client.get_flow_sentiment("AAPL")
    assert result == NEUTRAL


@pytest.mark.asyncio
async def test_unexpected_sentiment_returns_neutral() -> None:
    """Unrecognized sentiment value returns neutral sentinel."""
    client = UWClient(api_key="test-key")
    body = json.dumps({"sentiment": "mega_ultra_bullish"}).encode()
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_response = MagicMock()
        mock_response.read.return_value = body
        mock_urlopen.return_value = mock_response
        result = await client.get_flow_sentiment("AAPL")
    assert result == NEUTRAL


# ── Valid response parsing ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_valid_bullish_response() -> None:
    """Valid bullish response is returned correctly."""
    client = UWClient(api_key="test-key")
    body = json.dumps({"sentiment": "bullish"}).encode()
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_response = MagicMock()
        mock_response.read.return_value = body
        mock_urlopen.return_value = mock_response
        result = await client.get_flow_sentiment("AAPL")
    assert result == "bullish"


@pytest.mark.asyncio
async def test_valid_strongly_bearish_response() -> None:
    """Valid strongly_bearish response is returned correctly."""
    client = UWClient(api_key="test-key")
    body = json.dumps({"sentiment": "strongly_bearish"}).encode()
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_response = MagicMock()
        mock_response.read.return_value = body
        mock_urlopen.return_value = mock_response
        result = await client.get_flow_sentiment("AAPL")
    assert result == "strongly_bearish"


# ── Rate limiting ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_rate_limiting_enforces_delay() -> None:
    """Two rapid calls respect the 5-second rate limit window."""
    client = UWClient(api_key="test-key")
    body = json.dumps({"sentiment": "neutral"}).encode()

    call_times: list[float] = []
    original_sleep = asyncio.sleep

    async def tracking_sleep(duration: float) -> None:
        """Record that a sleep was requested but don't actually wait."""
        call_times.append(duration)

    with (
        patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen,
        patch("p500.data.uw_client.asyncio.sleep", side_effect=tracking_sleep),
    ):
        mock_response = MagicMock()
        mock_response.read.return_value = body
        mock_urlopen.return_value = mock_response

        # First call: no wait needed
        await client.get_flow_sentiment("AAPL")
        # Second call: should trigger rate limit sleep
        await client.get_flow_sentiment("TSLA")

    # The second call should have waited (sleep called with positive duration)
    assert len(call_times) >= 1
    assert any(t > 0 for t in call_times)


# ── Dark pool ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dark_pool_no_key_returns_none() -> None:
    """Dark pool with no API key returns None."""
    client = UWClient(api_key=None)
    result = await client.get_dark_pool("AAPL")
    assert result is None


@pytest.mark.asyncio
async def test_dark_pool_returns_data() -> None:
    """Dark pool returns parsed JSON on success."""
    client = UWClient(api_key="test-key")
    body = json.dumps({"volume": 123456, "notional": 9876543}).encode()
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_response = MagicMock()
        mock_response.read.return_value = body
        mock_urlopen.return_value = mock_response
        result = await client.get_dark_pool("AAPL")
    assert result == {"volume": 123456, "notional": 9876543}


@pytest.mark.asyncio
async def test_dark_pool_error_returns_none() -> None:
    """Dark pool returns None on HTTP error."""
    client = UWClient(api_key="test-key")
    with patch("p500.data.uw_client.urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = OSError("timeout")
        result = await client.get_dark_pool("AAPL")
    assert result is None
