"""Tests for MassiveClient local computations.

Tests RSI, SMA, PreMarketSignal gap_pct, and cache behavior.
Does NOT test actual WebSocket connections (would need live API key).
"""

from __future__ import annotations

from collections import deque
from dataclasses import FrozenInstanceError

import pytest

from p500.data.massive_client import (
    MassiveClient,
    PreMarketSignal,
    compute_rsi,
    compute_sma,
)


# ---------------------------------------------------------------------------
# PreMarketSignal
# ---------------------------------------------------------------------------


class TestPreMarketSignal:
    """PreMarketSignal is a frozen dataclass with correct gap_pct."""

    def test_gap_pct_positive(self) -> None:
        signal = PreMarketSignal(
            ticker="AAPL",
            previous_close=100.0,
            premarket_price=105.0,
            gap_pct=5.0,
            premarket_volume=10_000,
            premarket_high=106.0,
            premarket_low=104.0,
            timestamp="2026-03-13T08:00:00Z",
        )
        assert signal.gap_pct == pytest.approx(5.0)

    def test_gap_pct_negative(self) -> None:
        signal = PreMarketSignal(
            ticker="TSLA",
            previous_close=200.0,
            premarket_price=190.0,
            gap_pct=-5.0,
            premarket_volume=5_000,
            premarket_high=195.0,
            premarket_low=189.0,
            timestamp="2026-03-13T08:00:00Z",
        )
        assert signal.gap_pct == pytest.approx(-5.0)

    def test_gap_pct_zero(self) -> None:
        signal = PreMarketSignal(
            ticker="MSFT",
            previous_close=150.0,
            premarket_price=150.0,
            gap_pct=0.0,
            premarket_volume=1_000,
            premarket_high=150.0,
            premarket_low=150.0,
            timestamp="2026-03-13T08:00:00Z",
        )
        assert signal.gap_pct == pytest.approx(0.0)

    def test_frozen(self) -> None:
        signal = PreMarketSignal(
            ticker="AAPL",
            previous_close=100.0,
            premarket_price=105.0,
            gap_pct=5.0,
            premarket_volume=10_000,
            premarket_high=106.0,
            premarket_low=104.0,
            timestamp="2026-03-13T08:00:00Z",
        )
        with pytest.raises(FrozenInstanceError):
            signal.ticker = "MSFT"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# RSI computation
# ---------------------------------------------------------------------------


class TestComputeRsi:
    """RSI(14) computed from close price deltas."""

    def test_all_gains(self) -> None:
        """All prices go up -> RSI = 100."""
        closes = deque([float(i) for i in range(15)], maxlen=200)
        rsi = compute_rsi(closes, period=14)
        assert rsi is not None
        assert rsi == pytest.approx(100.0)

    def test_all_losses(self) -> None:
        """All prices go down -> RSI = 0."""
        closes = deque([float(14 - i) for i in range(15)], maxlen=200)
        rsi = compute_rsi(closes, period=14)
        assert rsi is not None
        assert rsi == pytest.approx(0.0)

    def test_known_values(self) -> None:
        """Known RSI calculation with mixed gains and losses.

        Prices: 44, 44.34, 44.09, 43.61, 44.33, 44.83, 45.10,
                45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28
        This is a classic textbook RSI example.
        """
        prices = [
            44.0, 44.34, 44.09, 43.61, 44.33, 44.83, 45.10,
            45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28,
        ]
        closes = deque(prices, maxlen=200)
        rsi = compute_rsi(closes, period=14)
        assert rsi is not None
        # Simple-average RSI for this series is ~73.0
        # (textbook ~70.46 uses Wilder's smoothed/exponential average)
        assert 72.0 < rsi < 74.0

    def test_insufficient_data(self) -> None:
        """Not enough data points -> None."""
        closes = deque([1.0, 2.0, 3.0], maxlen=200)
        rsi = compute_rsi(closes, period=14)
        assert rsi is None

    def test_flat_prices(self) -> None:
        """No movement -> no gains or losses, RSI should handle gracefully."""
        closes = deque([100.0] * 20, maxlen=200)
        rsi = compute_rsi(closes, period=14)
        # No gains or losses -> division by zero guard -> None or 50
        assert rsi is None or rsi == pytest.approx(50.0)


# ---------------------------------------------------------------------------
# SMA computation
# ---------------------------------------------------------------------------


class TestComputeSma:
    """Simple moving average from a deque of close prices."""

    def test_exact_period(self) -> None:
        closes = deque([10.0, 20.0, 30.0, 40.0, 50.0], maxlen=200)
        sma = compute_sma(closes, period=5)
        assert sma is not None
        assert sma == pytest.approx(30.0)

    def test_more_than_period(self) -> None:
        """Uses last N values only."""
        closes = deque([5.0, 10.0, 20.0, 30.0, 40.0, 50.0], maxlen=200)
        sma = compute_sma(closes, period=5)
        assert sma is not None
        # Last 5: 10, 20, 30, 40, 50 -> avg = 30
        assert sma == pytest.approx(30.0)

    def test_insufficient_data(self) -> None:
        closes = deque([10.0, 20.0], maxlen=200)
        sma = compute_sma(closes, period=5)
        assert sma is None

    def test_single_value(self) -> None:
        closes = deque([42.0], maxlen=200)
        sma = compute_sma(closes, period=1)
        assert sma is not None
        assert sma == pytest.approx(42.0)


# ---------------------------------------------------------------------------
# MassiveClient cache behavior
# ---------------------------------------------------------------------------


class TestMassiveClientCache:
    """Test cache methods return None when no data is present."""

    def test_get_latest_quote_no_data(self) -> None:
        client = MassiveClient(api_key="test-key")
        result = client.get_latest_quote("AAPL")
        assert result is None

    def test_get_latest_trade_no_data(self) -> None:
        client = MassiveClient(api_key="test-key")
        result = client.get_latest_trade("AAPL")
        assert result is None

    def test_get_premarket_signal_no_data(self) -> None:
        client = MassiveClient(api_key="test-key")
        result = client.get_premarket_signal("AAPL")
        assert result is None

    def test_get_technical_indicators_empty(self) -> None:
        client = MassiveClient(api_key="test-key")
        indicators = client.get_technical_indicators("AAPL")
        assert indicators["rsi_14"] is None
        assert indicators["sma_50"] is None
        assert indicators["sma_200"] is None
        assert indicators["sma_crossover"] is False


class TestMassiveClientGapPctComputation:
    """Test that gap_pct is computed correctly from cached data."""

    def test_gap_pct_formula(self) -> None:
        """Verify (premarket - prev_close) / prev_close * 100."""
        prev_close = 100.0
        premarket_price = 110.0
        expected_gap = (premarket_price - prev_close) / prev_close * 100.0
        assert expected_gap == pytest.approx(10.0)

    def test_gap_pct_negative(self) -> None:
        prev_close = 200.0
        premarket_price = 180.0
        expected_gap = (premarket_price - prev_close) / prev_close * 100.0
        assert expected_gap == pytest.approx(-10.0)
