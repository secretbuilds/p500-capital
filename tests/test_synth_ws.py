"""Tests for SynthWSClient: caching, message routing, REST fallback.

No real WebSocket or HTTP connections — all network I/O is mocked.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from p500.data.synth_ws import (
    DEFAULT_CHANNELS,
    SynthWSClient,
    _parse_percentiles,
    _parse_up_down,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client() -> SynthWSClient:
    """Create a SynthWSClient with a test API key."""
    return SynthWSClient(api_key="test-api-key")


# ---------------------------------------------------------------------------
# Cache operations: set data, get data, get None for missing
# ---------------------------------------------------------------------------


class TestCacheReads:
    """Cache reads return None for missing tickers and cached data for set tickers."""

    def test_get_percentiles_missing_ticker(self, client: SynthWSClient) -> None:
        """Returns None when ticker has no cached data."""
        assert client.get_percentiles("AAPL") is None

    def test_get_lp_probs_missing_ticker(self, client: SynthWSClient) -> None:
        """Returns None when ticker has no cached data."""
        assert client.get_lp_probs("AAPL") is None

    def test_get_up_down_missing_ticker(self, client: SynthWSClient) -> None:
        """Returns None when ticker has no cached data."""
        assert client.get_up_down("AAPL") is None

    def test_get_volatility_missing_ticker(self, client: SynthWSClient) -> None:
        """Returns None when ticker has no cached data."""
        assert client.get_volatility("AAPL") is None

    def test_last_update_time_missing_ticker(self, client: SynthWSClient) -> None:
        """Returns None when ticker has no cached data."""
        assert client.last_update_time_for("AAPL") is None

    def test_get_percentiles_after_cache_update(
        self, client: SynthWSClient
    ) -> None:
        """Returns cached percentile data after an update."""
        percentiles = [(5.0, 100.0), (50.0, 110.0), (95.0, 120.0)]
        client._update_cache("AAPL", "prediction_percentiles", percentiles)
        result = client.get_percentiles("AAPL")
        assert result == percentiles

    def test_get_lp_probs_after_cache_update(
        self, client: SynthWSClient
    ) -> None:
        """Returns cached LP probability data after an update."""
        lp_data = {"probability_above": {"5%": 0.8}, "probability_below": {"5%": 0.2}}
        client._update_cache("AAPL", "lp_probabilities", lp_data)
        result = client.get_lp_probs("AAPL")
        assert result == lp_data

    def test_get_up_down_after_cache_update(
        self, client: SynthWSClient
    ) -> None:
        """Returns cached up/down probability after an update."""
        client._update_cache("AAPL", "polymarket_up_down", 0.62)
        result = client.get_up_down("AAPL")
        assert result == 0.62

    def test_get_volatility_after_cache_update(
        self, client: SynthWSClient
    ) -> None:
        """Returns cached volatility data after an update."""
        vol_data = {"forecast_vol": 0.25, "realized_vol": 0.22}
        client._update_cache("AAPL", "volatility", vol_data)
        result = client.get_volatility("AAPL")
        assert result == vol_data

    def test_cache_update_does_not_mutate_old_cache(
        self, client: SynthWSClient
    ) -> None:
        """Updating cache creates a new dict, not mutating the old one."""
        client._update_cache("AAPL", "prediction_percentiles", [(50.0, 100.0)])
        old_cache = client._caches["AAPL"]

        client._update_cache("AAPL", "volatility", {"vol": 0.3})
        new_cache = client._caches["AAPL"]

        # Old cache should not be the same object
        assert old_cache is not new_cache
        # Old cache still has None for volatility
        assert old_cache.get("volatility") is None

    def test_multiple_tickers_independent(self, client: SynthWSClient) -> None:
        """Each ticker has its own independent cache."""
        client._update_cache("AAPL", "polymarket_up_down", 0.55)
        client._update_cache("TSLA", "polymarket_up_down", 0.72)

        assert client.get_up_down("AAPL") == 0.55
        assert client.get_up_down("TSLA") == 0.72


# ---------------------------------------------------------------------------
# Message routing: mock messages route to correct cache
# ---------------------------------------------------------------------------


class TestMessageRouting:
    """Incoming WebSocket messages are routed to the correct cache slot."""

    def test_percentiles_message_routed(self, client: SynthWSClient) -> None:
        """Prediction percentiles message updates the percentiles cache."""
        msg = json.dumps({
            "type": "prediction_percentiles",
            "asset": "AAPL",
            "data": {
                "percentiles": {
                    "0.5": 145.0,
                    "5": 148.0,
                    "20": 152.0,
                    "35": 155.0,
                    "50": 158.0,
                    "65": 161.0,
                    "80": 164.0,
                    "95": 170.0,
                    "99.5": 175.0,
                },
            },
        })
        client._process_message(msg)

        result = client.get_percentiles("AAPL")
        assert result is not None
        assert len(result) == 9
        assert result[0] == (0.5, 145.0)
        assert result[-1] == (99.5, 175.0)

    def test_lp_probabilities_message_routed(
        self, client: SynthWSClient
    ) -> None:
        """LP probabilities message updates the lp_probabilities cache."""
        lp_data = {
            "probability_above": {"5%": 0.8, "10%": 0.6},
            "probability_below": {"5%": 0.15, "10%": 0.05},
        }
        msg = json.dumps({
            "type": "lp_probabilities",
            "asset": "NVDA",
            "data": lp_data,
        })
        client._process_message(msg)

        result = client.get_lp_probs("NVDA")
        assert result is not None
        assert result == lp_data

    def test_up_down_message_routed(self, client: SynthWSClient) -> None:
        """Polymarket up-down message updates the up_down cache."""
        msg = json.dumps({
            "type": "polymarket_up_down",
            "asset": "SPY",
            "data": {"synth_probability_up": 0.58},
        })
        client._process_message(msg)

        result = client.get_up_down("SPY")
        assert result is not None
        assert result == pytest.approx(0.58)

    def test_volatility_message_routed(self, client: SynthWSClient) -> None:
        """Volatility message updates the volatility cache."""
        vol_data = {
            "forecast_future_vol": 0.28,
            "forecast_past_vol": 0.25,
            "realized_vol": 0.24,
        }
        msg = json.dumps({
            "type": "volatility",
            "asset": "BTC",
            "data": vol_data,
        })
        client._process_message(msg)

        result = client.get_volatility("BTC")
        assert result is not None
        assert result == vol_data

    def test_unknown_channel_ignored(self, client: SynthWSClient) -> None:
        """Messages with unknown channel type are ignored without error."""
        msg = json.dumps({
            "type": "unknown_channel",
            "asset": "AAPL",
            "data": {"foo": "bar"},
        })
        client._process_message(msg)  # Should not raise

        # No data should be cached
        assert client.get_percentiles("AAPL") is None

    def test_malformed_json_ignored(self, client: SynthWSClient) -> None:
        """Malformed JSON messages are ignored without error."""
        client._process_message("not valid json {{{")  # Should not raise

    def test_non_dict_message_ignored(self, client: SynthWSClient) -> None:
        """Non-dict JSON messages are ignored without error."""
        client._process_message(json.dumps([1, 2, 3]))  # Should not raise

    def test_message_without_type_ignored(self, client: SynthWSClient) -> None:
        """Messages without type/channel field are silently handled."""
        msg = json.dumps({"asset": "AAPL", "data": {}})
        client._process_message(msg)  # Should not raise

    def test_message_without_ticker_ignored(
        self, client: SynthWSClient
    ) -> None:
        """Messages without asset/ticker field are silently handled."""
        msg = json.dumps({"type": "volatility", "data": {}})
        client._process_message(msg)  # Should not raise

    def test_channel_field_alias(self, client: SynthWSClient) -> None:
        """Messages using 'channel' instead of 'type' are also routed."""
        msg = json.dumps({
            "channel": "volatility",
            "asset": "ETH",
            "data": {"realized_vol": 0.5},
        })
        client._process_message(msg)

        result = client.get_volatility("ETH")
        assert result is not None
        assert result["realized_vol"] == 0.5

    def test_ticker_field_alias(self, client: SynthWSClient) -> None:
        """Messages using 'ticker' instead of 'asset' are also routed."""
        msg = json.dumps({
            "type": "volatility",
            "ticker": "SOL",
            "data": {"realized_vol": 0.7},
        })
        client._process_message(msg)

        result = client.get_volatility("SOL")
        assert result is not None


# ---------------------------------------------------------------------------
# last_update_time updates on new data
# ---------------------------------------------------------------------------


class TestLastUpdateTime:
    """last_update_time tracks when cache was last refreshed."""

    def test_last_update_time_none_initially(
        self, client: SynthWSClient
    ) -> None:
        """No last_update_time before any data arrives."""
        assert client.last_update_time is None

    def test_last_update_time_set_on_cache_update(
        self, client: SynthWSClient
    ) -> None:
        """last_update_time is set when cache is updated."""
        before = datetime.now(tz=timezone.utc)
        client._update_cache("AAPL", "volatility", {"vol": 0.3})
        after = datetime.now(tz=timezone.utc)

        update_time = client.last_update_time_for("AAPL")
        assert update_time is not None
        assert before <= update_time <= after

    def test_last_update_time_updates_on_new_message(
        self, client: SynthWSClient
    ) -> None:
        """last_update_time updates when a new WS message is processed."""
        msg = json.dumps({
            "type": "volatility",
            "asset": "AAPL",
            "data": {"vol": 0.2},
        })
        client._process_message(msg)

        first_update = client.last_update_time_for("AAPL")
        assert first_update is not None

        # Process another message
        msg2 = json.dumps({
            "type": "volatility",
            "asset": "AAPL",
            "data": {"vol": 0.25},
        })
        client._process_message(msg2)

        second_update = client.last_update_time_for("AAPL")
        assert second_update is not None
        assert second_update >= first_update

    def test_global_last_update_time_tracks_most_recent(
        self, client: SynthWSClient
    ) -> None:
        """Global last_update_time returns the most recent across all tickers."""
        client._update_cache("AAPL", "volatility", {"vol": 0.2})
        aapl_time = client.last_update_time_for("AAPL")

        client._update_cache("TSLA", "volatility", {"vol": 0.4})
        tsla_time = client.last_update_time_for("TSLA")

        global_time = client.last_update_time
        assert global_time is not None
        assert global_time >= aapl_time
        assert global_time == tsla_time


# ---------------------------------------------------------------------------
# Subscription management
# ---------------------------------------------------------------------------


class TestSubscription:
    """subscribe() tracks channels and initializes cache."""

    @pytest.mark.asyncio
    async def test_subscribe_initializes_cache(
        self, client: SynthWSClient
    ) -> None:
        """Subscribing to a ticker initializes its cache entry."""
        await client.subscribe("AAPL")

        assert "AAPL" in client._caches
        assert client.get_percentiles("AAPL") is None
        assert client.get_volatility("AAPL") is None

    @pytest.mark.asyncio
    async def test_subscribe_default_channels(
        self, client: SynthWSClient
    ) -> None:
        """Default channels are used when none specified."""
        await client.subscribe("AAPL")

        assert "AAPL" in client._subscriptions
        assert client._subscriptions["AAPL"] == list(DEFAULT_CHANNELS)

    @pytest.mark.asyncio
    async def test_subscribe_custom_channels(
        self, client: SynthWSClient
    ) -> None:
        """Custom channels are stored correctly."""
        await client.subscribe("AAPL", channels=["volatility"])

        assert client._subscriptions["AAPL"] == ["volatility"]

    @pytest.mark.asyncio
    async def test_subscribe_multiple_tickers(
        self, client: SynthWSClient
    ) -> None:
        """Multiple tickers can be subscribed independently."""
        await client.subscribe("AAPL")
        await client.subscribe("TSLA", channels=["volatility"])

        assert "AAPL" in client._subscriptions
        assert "TSLA" in client._subscriptions
        assert len(client._subscriptions["AAPL"]) == 4
        assert len(client._subscriptions["TSLA"]) == 1


# ---------------------------------------------------------------------------
# Connection state
# ---------------------------------------------------------------------------


class TestConnectionState:
    """is_connected() tracks WebSocket connection status."""

    def test_not_connected_initially(self, client: SynthWSClient) -> None:
        """Client is not connected before connect() is called."""
        assert client.is_connected() is False

    def test_last_update_time_property_none_initially(
        self, client: SynthWSClient
    ) -> None:
        """last_update_time property is None before any data."""
        assert client.last_update_time is None


# ---------------------------------------------------------------------------
# Parse helpers
# ---------------------------------------------------------------------------


class TestParsePercentiles:
    """_parse_percentiles handles multiple API response formats."""

    def test_parse_dict_format(self) -> None:
        """Parses {percentiles: {level: value}} format."""
        data = {"percentiles": {"0.5": 100, "50": 110, "99.5": 120}}
        result = _parse_percentiles(data)
        assert result is not None
        assert len(result) == 3
        assert result[0] == (0.5, 100.0)
        assert result[1] == (50.0, 110.0)
        assert result[2] == (99.5, 120.0)

    def test_parse_list_format(self) -> None:
        """Parses [{percentile: x, value: y}] format."""
        data = [
            {"percentile": 5, "value": 105},
            {"percentile": 95, "value": 115},
        ]
        result = _parse_percentiles(data)
        assert result is not None
        assert len(result) == 2
        assert result[0] == (5.0, 105.0)
        assert result[1] == (95.0, 115.0)

    def test_parse_nested_data_format(self) -> None:
        """Parses {data: [{percentile: x, value: y}]} format."""
        data = {
            "data": [
                {"percentile": 50, "value": 200},
            ]
        }
        result = _parse_percentiles(data)
        assert result is not None
        assert len(result) == 1
        assert result[0] == (50.0, 200.0)

    def test_parse_none_returns_none(self) -> None:
        """None input returns None."""
        assert _parse_percentiles(None) is None

    def test_parse_empty_dict_returns_none(self) -> None:
        """Empty dict with no percentiles returns None."""
        assert _parse_percentiles({}) is None

    def test_parse_empty_list_returns_none(self) -> None:
        """Empty list returns None."""
        assert _parse_percentiles([]) is None


class TestParseUpDown:
    """_parse_up_down extracts up probability from various formats."""

    def test_direct_field(self) -> None:
        """Parses {synth_probability_up: value} format."""
        result = _parse_up_down({"synth_probability_up": 0.62})
        assert result == pytest.approx(0.62)

    def test_nested_in_data(self) -> None:
        """Parses {data: {synth_probability_up: value}} format."""
        result = _parse_up_down({"data": {"synth_probability_up": 0.45}})
        assert result == pytest.approx(0.45)

    def test_none_returns_none(self) -> None:
        """None input returns None."""
        assert _parse_up_down(None) is None

    def test_missing_field_returns_none(self) -> None:
        """Dict without the expected field returns None."""
        assert _parse_up_down({"other_field": 0.5}) is None


# ---------------------------------------------------------------------------
# REST fallback
# ---------------------------------------------------------------------------


class TestRESTFallback:
    """REST fallback methods fetch data when WS is unavailable."""

    @pytest.mark.asyncio
    async def test_get_percentiles_rest_success(
        self, client: SynthWSClient
    ) -> None:
        """REST fallback returns parsed percentiles and updates cache."""
        response_data = {
            "percentiles": {
                "0.5": 145.0,
                "50": 158.0,
                "99.5": 175.0,
            }
        }
        body = json.dumps(response_data).encode()

        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = body
            mock_urlopen.return_value = mock_response

            result = await client.get_percentiles_rest("AAPL")

        assert result is not None
        assert len(result) == 3
        assert result[0] == (0.5, 145.0)

        # Cache should be updated
        cached = client.get_percentiles("AAPL")
        assert cached == result

    @pytest.mark.asyncio
    async def test_get_percentiles_rest_failure(
        self, client: SynthWSClient
    ) -> None:
        """REST fallback returns None on HTTP failure."""
        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_urlopen.side_effect = OSError("Connection refused")
            result = await client.get_percentiles_rest("AAPL")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_up_down_rest_success(
        self, client: SynthWSClient
    ) -> None:
        """REST fallback for up-down returns parsed probability."""
        body = json.dumps({"synth_probability_up": 0.63}).encode()

        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = body
            mock_urlopen.return_value = mock_response

            result = await client.get_up_down_rest("SPY")

        assert result == pytest.approx(0.63)

        # Cache should be updated
        cached = client.get_up_down("SPY")
        assert cached == pytest.approx(0.63)

    @pytest.mark.asyncio
    async def test_get_volatility_rest_success(
        self, client: SynthWSClient
    ) -> None:
        """REST fallback for volatility returns parsed dict."""
        vol_data = {"forecast_vol": 0.28, "realized_vol": 0.24}
        body = json.dumps(vol_data).encode()

        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = body
            mock_urlopen.return_value = mock_response

            result = await client.get_volatility_rest("ETH")

        assert result is not None
        assert result["forecast_vol"] == 0.28

    @pytest.mark.asyncio
    async def test_get_lp_probs_rest_success(
        self, client: SynthWSClient
    ) -> None:
        """REST fallback for LP probabilities returns parsed dict."""
        lp_data = {"probability_above": {"5%": 0.75}}
        body = json.dumps(lp_data).encode()

        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = body
            mock_urlopen.return_value = mock_response

            result = await client.get_lp_probs_rest("AAPL")

        assert result is not None
        assert result["probability_above"]["5%"] == 0.75

    @pytest.mark.asyncio
    async def test_rest_uses_correct_auth_header(
        self, client: SynthWSClient
    ) -> None:
        """REST requests include the Apikey authorization header."""
        body = json.dumps({"percentiles": {"50": 100}}).encode()

        with patch(
            "p500.data.synth_ws.urllib.request.urlopen"
        ) as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = body
            mock_urlopen.return_value = mock_response

            await client.get_percentiles_rest("AAPL")

            # Verify the Request object has correct auth
            call_args = mock_urlopen.call_args
            request_obj = call_args[0][0]
            auth_header = request_obj.get_header("Authorization")
            assert auth_header == "Apikey test-api-key"
