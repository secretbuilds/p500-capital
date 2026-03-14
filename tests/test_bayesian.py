"""Tests for Bayesian log-odds combination module."""

from __future__ import annotations

import math

import pytest

from p500.math.bayesian import (
    UW_LIKELIHOOD_RATIOS,
    bayesian_combine,
    logit,
    sigmoid,
)


class TestLogit:
    def test_midpoint(self) -> None:
        assert logit(0.5) == pytest.approx(0.0)

    def test_known_value(self) -> None:
        # logit(0.75) = ln(0.75/0.25) = ln(3)
        assert logit(0.75) == pytest.approx(math.log(3))

    def test_invalid_zero_raises(self) -> None:
        with pytest.raises(ValueError, match="p must be in"):
            logit(0.0)

    def test_invalid_one_raises(self) -> None:
        with pytest.raises(ValueError, match="p must be in"):
            logit(1.0)


class TestSigmoid:
    def test_zero_is_half(self) -> None:
        assert sigmoid(0.0) == pytest.approx(0.5)

    def test_large_positive(self) -> None:
        assert sigmoid(10.0) == pytest.approx(1.0, abs=1e-4)

    def test_large_negative(self) -> None:
        assert sigmoid(-10.0) == pytest.approx(0.0, abs=1e-4)

    def test_roundtrip_with_logit(self) -> None:
        for p in [0.1, 0.25, 0.5, 0.75, 0.9]:
            assert sigmoid(logit(p)) == pytest.approx(p)

    def test_non_finite_raises(self) -> None:
        with pytest.raises(ValueError, match="finite"):
            sigmoid(float("inf"))


class TestBayesianCombine:
    def test_neutral_no_shrinkage_is_identity(self) -> None:
        """Neutral UW + no premarket gap + full shrinkage at VIX=18
        should return p_synth unchanged."""
        result = bayesian_combine(
            p_synth=0.6,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=None,
        )
        assert result == pytest.approx(0.6)

    def test_neutral_with_no_gap_identity(self) -> None:
        """Neutral UW + gap of 0% (within no-effect zone) is identity."""
        result = bayesian_combine(
            p_synth=0.45,
            vix=10.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=0.5,
        )
        assert result == pytest.approx(0.45)

    def test_vix_18_shrinkage_is_one(self) -> None:
        """At VIX=18, VIX shrinkage is 1.0, so full signal passes."""
        # Bullish UW should shift probability up
        result = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="bullish",
        )
        assert result > 0.5

    def test_vix_38_shrinkage_is_half(self) -> None:
        """At VIX=38, shrinkage = 1/(1+0.05*20) = 1/2 = 0.5."""
        # Same bullish signal at VIX=38 should have less effect than VIX=18
        result_low_vix = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="bullish",
        )
        result_high_vix = bayesian_combine(
            p_synth=0.5,
            vix=38.0,
            event_shrinkage=1.0,
            uw_signal="bullish",
        )
        # Both should be > 0.5 (bullish), but high VIX less so
        assert result_low_vix > result_high_vix > 0.5

        # Verify the actual VIX shrinkage factor at VIX=38
        # shrinkage = 1 / (1 + 0.05 * 20) = 0.5
        # At VIX=18 with neutral + bullish LR:
        #   logit_post = logit(0.5) + 1.0 * ln(1.571) = ln(1.571)
        # At VIX=38:
        #   logit_post = logit(0.5) + 0.5 * ln(1.571) = 0.5 * ln(1.571)
        expected_low = sigmoid(math.log(1.571))
        expected_high = sigmoid(0.5 * math.log(1.571))
        assert result_low_vix == pytest.approx(expected_low)
        assert result_high_vix == pytest.approx(expected_high)

    def test_event_shrinkage_zero_is_identity(self) -> None:
        """When event_shrinkage=0, all auxiliary signals are ignored."""
        result = bayesian_combine(
            p_synth=0.7,
            vix=18.0,
            event_shrinkage=0.0,
            uw_signal="strongly_bullish",
            premarket_gap_pct=3.0,
        )
        assert result == pytest.approx(0.7)

    def test_output_always_in_unit_interval(self) -> None:
        """Result must always be in (0, 1)."""
        test_cases = [
            (0.01, 10.0, 1.0, "strongly_bearish", -3.0),
            (0.99, 10.0, 1.0, "strongly_bullish", 3.0),
            (0.5, 50.0, 1.0, "neutral", None),
            (0.1, 18.0, 0.5, "bearish", -1.5),
        ]
        for p_synth, vix, shrink, uw, gap in test_cases:
            result = bayesian_combine(p_synth, vix, shrink, uw, gap)
            assert 0.0 < result < 1.0, (
                f"Output {result} not in (0,1) for inputs "
                f"p={p_synth}, vix={vix}, shrink={shrink}, uw={uw}, gap={gap}"
            )

    def test_premarket_gap_large_positive(self) -> None:
        """Gap > +2% applies LR=1.5, shifting probability up."""
        baseline = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=None,
        )
        with_gap = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=2.5,
        )
        assert with_gap > baseline
        # Expected: sigmoid(logit(0.5) + 1.0 * ln(1.5)) = sigmoid(ln(1.5))
        assert with_gap == pytest.approx(sigmoid(math.log(1.5)))

    def test_premarket_gap_moderate_positive(self) -> None:
        """Gap > +1% (but <= +2%) applies LR=1.3."""
        result = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=1.5,
        )
        assert result == pytest.approx(sigmoid(math.log(1.3)))

    def test_premarket_gap_large_negative(self) -> None:
        """Gap < -2% applies LR=0.67, shifting probability down."""
        result = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=-2.5,
        )
        assert result < 0.5
        assert result == pytest.approx(sigmoid(math.log(0.67)))

    def test_premarket_gap_moderate_negative(self) -> None:
        """Gap < -1% (but >= -2%) applies LR=0.77."""
        result = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=-1.5,
        )
        assert result == pytest.approx(sigmoid(math.log(0.77)))

    def test_premarket_gap_neutral_zone(self) -> None:
        """Gap between -1% and +1% has no effect (LR=1.0)."""
        result = bayesian_combine(
            p_synth=0.5,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="neutral",
            premarket_gap_pct=0.5,
        )
        assert result == pytest.approx(0.5)

    def test_all_uw_signals_accepted(self) -> None:
        """All defined UW signals should be accepted without error."""
        for signal in UW_LIKELIHOOD_RATIOS:
            result = bayesian_combine(
                p_synth=0.5, vix=18.0, event_shrinkage=1.0, uw_signal=signal
            )
            assert 0.0 < result < 1.0

    def test_invalid_p_synth_raises(self) -> None:
        with pytest.raises(ValueError, match="p_synth"):
            bayesian_combine(0.0, 18.0, 1.0, "neutral")
        with pytest.raises(ValueError, match="p_synth"):
            bayesian_combine(1.0, 18.0, 1.0, "neutral")

    def test_invalid_vix_raises(self) -> None:
        with pytest.raises(ValueError, match="vix"):
            bayesian_combine(0.5, -1.0, 1.0, "neutral")

    def test_invalid_event_shrinkage_raises(self) -> None:
        with pytest.raises(ValueError, match="event_shrinkage"):
            bayesian_combine(0.5, 18.0, -0.1, "neutral")
        with pytest.raises(ValueError, match="event_shrinkage"):
            bayesian_combine(0.5, 18.0, 1.1, "neutral")

    def test_invalid_uw_signal_raises(self) -> None:
        with pytest.raises(ValueError, match="uw_signal"):
            bayesian_combine(0.5, 18.0, 1.0, "unknown")

    def test_non_finite_gap_raises(self) -> None:
        with pytest.raises(ValueError, match="premarket_gap_pct"):
            bayesian_combine(0.5, 18.0, 1.0, "neutral", float("inf"))
