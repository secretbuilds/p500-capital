"""Tests for drawdown heat zone system."""

import pytest

from p500.risk.heat import (
    HeatZone,
    compute_drawdown,
    compute_heat_zone,
    heat_multiplier,
    max_per_trade_pct,
)


# --- compute_drawdown ---


class TestComputeDrawdown:
    def test_no_drawdown_equal(self) -> None:
        assert compute_drawdown(current_equity=10000, peak_equity=10000) == 0.0

    def test_no_drawdown_above_peak(self) -> None:
        assert compute_drawdown(current_equity=11000, peak_equity=10000) == 0.0

    def test_ten_percent_drawdown(self) -> None:
        result = compute_drawdown(current_equity=9000, peak_equity=10000)
        assert result == pytest.approx(0.10)

    def test_fifty_percent_drawdown(self) -> None:
        result = compute_drawdown(current_equity=5000, peak_equity=10000)
        assert result == pytest.approx(0.50)

    def test_full_drawdown(self) -> None:
        result = compute_drawdown(current_equity=0, peak_equity=10000)
        assert result == pytest.approx(1.0)

    def test_peak_zero_returns_zero(self) -> None:
        assert compute_drawdown(current_equity=0, peak_equity=0) == 0.0


# --- compute_heat_zone boundary values ---


class TestComputeHeatZone:
    def test_zero_drawdown_is_green(self) -> None:
        assert compute_heat_zone(0.0) == HeatZone.GREEN

    def test_just_below_ten_is_green(self) -> None:
        assert compute_heat_zone(0.0999) == HeatZone.GREEN

    def test_ten_percent_is_yellow(self) -> None:
        assert compute_heat_zone(0.10) == HeatZone.YELLOW

    def test_just_below_fifteen_is_yellow(self) -> None:
        assert compute_heat_zone(0.1499) == HeatZone.YELLOW

    def test_fifteen_percent_is_orange(self) -> None:
        assert compute_heat_zone(0.15) == HeatZone.ORANGE

    def test_just_below_twentyfive_is_orange(self) -> None:
        assert compute_heat_zone(0.2499) == HeatZone.ORANGE

    def test_twentyfive_percent_is_red(self) -> None:
        assert compute_heat_zone(0.25) == HeatZone.RED

    def test_just_below_thirtyfive_is_red(self) -> None:
        assert compute_heat_zone(0.3499) == HeatZone.RED

    def test_thirtyfive_percent_is_black(self) -> None:
        assert compute_heat_zone(0.35) == HeatZone.BLACK

    def test_fifty_percent_is_black(self) -> None:
        assert compute_heat_zone(0.50) == HeatZone.BLACK


# --- heat_multiplier ---


class TestHeatMultiplier:
    def test_green(self) -> None:
        assert heat_multiplier(HeatZone.GREEN) == 1.0

    def test_yellow(self) -> None:
        assert heat_multiplier(HeatZone.YELLOW) == 0.75

    def test_orange(self) -> None:
        assert heat_multiplier(HeatZone.ORANGE) == 0.50

    def test_red(self) -> None:
        assert heat_multiplier(HeatZone.RED) == 0.25

    def test_black_no_trading(self) -> None:
        assert heat_multiplier(HeatZone.BLACK) == 0.0


# --- max_per_trade_pct ---


class TestMaxPerTradePct:
    def test_green(self) -> None:
        assert max_per_trade_pct(HeatZone.GREEN) == 0.05

    def test_yellow(self) -> None:
        assert max_per_trade_pct(HeatZone.YELLOW) == 0.04

    def test_orange(self) -> None:
        assert max_per_trade_pct(HeatZone.ORANGE) == 0.03

    def test_red(self) -> None:
        assert max_per_trade_pct(HeatZone.RED) == 0.01

    def test_black_no_trading(self) -> None:
        assert max_per_trade_pct(HeatZone.BLACK) == 0.0
