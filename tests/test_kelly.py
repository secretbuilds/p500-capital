"""Tests for 4-factor Kelly position sizing."""

import pytest

from p500.math.kelly import (
    baker_mchale_shrinkage,
    conviction_tier,
    kelly_size,
    raw_kelly,
)


# ---------------------------------------------------------------------------
# raw_kelly
# ---------------------------------------------------------------------------


class TestRawKelly:
    """Tests for the raw Kelly fraction calculation."""

    def test_positive_edge(self):
        """Positive edge returns a positive fraction."""
        result = raw_kelly(p_combined=0.6, p_debiased=0.5)
        assert result > 0

    def test_no_edge(self):
        """Fair odds produce zero Kelly fraction."""
        result = raw_kelly(p_combined=0.5, p_debiased=0.5)
        assert result == 0.0

    def test_negative_edge(self):
        """Negative edge returns a negative Kelly fraction."""
        result = raw_kelly(p_combined=0.4, p_debiased=0.5)
        assert result < 0

    def test_quarter_kelly_less_than_full(self):
        """Quarter Kelly should be strictly less than full Kelly."""
        # Use a small edge so neither case hits the 5% cap.
        pos_quarter, _ = kelly_size(
            p_combined=0.52,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=100,
            signals_agree_pct=0.9,
            kelly_base=0.25,
        )
        pos_full, _ = kelly_size(
            p_combined=0.52,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=100,
            signals_agree_pct=0.9,
            kelly_base=1.0,
        )
        assert pos_quarter < pos_full

    def test_validates_p_combined_low(self):
        with pytest.raises(ValueError):
            raw_kelly(p_combined=-0.1, p_debiased=0.5)

    def test_validates_p_combined_high(self):
        with pytest.raises(ValueError):
            raw_kelly(p_combined=1.1, p_debiased=0.5)

    def test_validates_p_debiased_low(self):
        with pytest.raises(ValueError):
            raw_kelly(p_combined=0.5, p_debiased=0.0)

    def test_validates_p_debiased_high(self):
        with pytest.raises(ValueError):
            raw_kelly(p_combined=0.5, p_debiased=1.0)


# ---------------------------------------------------------------------------
# baker_mchale_shrinkage
# ---------------------------------------------------------------------------


class TestBakerMcHaleShrinkage:
    """Tests for Baker-McHale shrinkage factor."""

    def test_n_equals_1(self):
        """n=1 should produce 0.5 shrinkage."""
        assert baker_mchale_shrinkage(n_trades=1) == 0.5

    def test_n_equals_100(self):
        """n=100 should produce ~0.99 shrinkage."""
        result = baker_mchale_shrinkage(n_trades=100)
        assert abs(result - (100 / 101)) < 1e-9

    def test_n_equals_0(self):
        """n=0 should produce 0 shrinkage (no history)."""
        assert baker_mchale_shrinkage(n_trades=0) == 0.0

    def test_large_n(self):
        """Large n should approach 1.0."""
        result = baker_mchale_shrinkage(n_trades=10_000)
        assert result > 0.999

    def test_validates_negative(self):
        with pytest.raises(ValueError):
            baker_mchale_shrinkage(n_trades=-1)


# ---------------------------------------------------------------------------
# conviction_tier
# ---------------------------------------------------------------------------


class TestConvictionTier:
    """Tests for conviction tier assignment."""

    def test_tier_a_at_80(self):
        """80% agreement should be tier A."""
        tier, mult = conviction_tier(signals_agree_pct=0.80)
        assert tier == "A"
        assert mult == 1.0

    def test_tier_a_above_80(self):
        """Above 80% agreement should be tier A."""
        tier, mult = conviction_tier(signals_agree_pct=0.95)
        assert tier == "A"
        assert mult == 1.0

    def test_tier_b_at_50(self):
        """50% agreement should be tier B."""
        tier, mult = conviction_tier(signals_agree_pct=0.50)
        assert tier == "B"
        assert mult == 0.5

    def test_tier_b_between_50_and_80(self):
        """Between 50% and 80% should be tier B."""
        tier, mult = conviction_tier(signals_agree_pct=0.70)
        assert tier == "B"
        assert mult == 0.5

    def test_tier_c_at_40(self):
        """40% agreement should be tier C."""
        tier, mult = conviction_tier(signals_agree_pct=0.40)
        assert tier == "C"
        assert mult == 0.25

    def test_tier_c_below_50(self):
        """Below 50% should be tier C."""
        tier, mult = conviction_tier(signals_agree_pct=0.10)
        assert tier == "C"
        assert mult == 0.25

    def test_validates_low(self):
        with pytest.raises(ValueError):
            conviction_tier(signals_agree_pct=-0.1)

    def test_validates_high(self):
        with pytest.raises(ValueError):
            conviction_tier(signals_agree_pct=1.1)


# ---------------------------------------------------------------------------
# kelly_size
# ---------------------------------------------------------------------------


class TestKellySize:
    """Tests for the full 4-factor Kelly sizing function."""

    def test_positive_edge_returns_position(self):
        """Positive edge should yield a non-zero position."""
        pos, audit = kelly_size(
            p_combined=0.65,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=50,
            signals_agree_pct=0.85,
        )
        assert pos > 0

    def test_negative_edge_returns_zero(self):
        """Negative edge should return position_size = 0."""
        pos, audit = kelly_size(
            p_combined=0.40,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=50,
            signals_agree_pct=0.85,
        )
        assert pos == 0.0

    def test_five_percent_cap_enforced(self):
        """Position should never exceed 5% of bankroll."""
        bankroll = 100_000
        # Use extreme parameters to try to exceed 5%
        pos, audit = kelly_size(
            p_combined=0.95,
            p_debiased=0.1,
            bankroll=bankroll,
            n_trades=1000,
            signals_agree_pct=0.99,
            kelly_base=1.0,
            heat_multiplier=5.0,
        )
        assert pos <= 0.05 * bankroll

    def test_audit_trail_has_all_keys(self):
        """Audit dict must contain all expected keys."""
        expected_keys = {
            "raw_kelly",
            "bm_shrinkage",
            "tier",
            "tier_mult",
            "kelly_base",
            "heat_multiplier",
            "final_fraction",
            "position_size",
        }
        _, audit = kelly_size(
            p_combined=0.60,
            p_debiased=0.5,
            bankroll=50_000,
            n_trades=20,
            signals_agree_pct=0.75,
        )
        assert set(audit.keys()) == expected_keys

    def test_formula_correctness(self):
        """Verify the 4-factor multiplication formula."""
        p_combined = 0.60
        p_debiased = 0.50
        bankroll = 100_000
        n_trades = 10
        signals_agree_pct = 0.85
        kelly_base = 0.25
        heat_multiplier = 1.0

        pos, audit = kelly_size(
            p_combined=p_combined,
            p_debiased=p_debiased,
            bankroll=bankroll,
            n_trades=n_trades,
            signals_agree_pct=signals_agree_pct,
            kelly_base=kelly_base,
            heat_multiplier=heat_multiplier,
        )

        rk = raw_kelly(p_combined, p_debiased)
        bm = baker_mchale_shrinkage(n_trades)
        _, tier_mult = conviction_tier(signals_agree_pct)

        expected_fraction = rk * bm * tier_mult * kelly_base * heat_multiplier
        expected_pos = min(expected_fraction * bankroll, 0.05 * bankroll)

        assert abs(pos - expected_pos) < 1e-9
        assert abs(audit["final_fraction"] - expected_fraction) < 1e-9

    def test_heat_multiplier_scales_position(self):
        """Heat multiplier should scale position proportionally."""
        # Use a small edge so neither heat=1 nor heat=2 hits the 5% cap.
        pos1, _ = kelly_size(
            p_combined=0.52,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=50,
            signals_agree_pct=0.85,
            heat_multiplier=1.0,
        )
        pos2, _ = kelly_size(
            p_combined=0.52,
            p_debiased=0.5,
            bankroll=100_000,
            n_trades=50,
            signals_agree_pct=0.85,
            heat_multiplier=2.0,
        )
        # pos2 should be 2x pos1 (neither hits the 5% cap)
        assert abs(pos2 - 2 * pos1) < 1e-9

    def test_validates_bankroll(self):
        with pytest.raises(ValueError):
            kelly_size(
                p_combined=0.60,
                p_debiased=0.5,
                bankroll=-1000,
                n_trades=50,
                signals_agree_pct=0.85,
            )

    def test_validates_kelly_base(self):
        with pytest.raises(ValueError):
            kelly_size(
                p_combined=0.60,
                p_debiased=0.5,
                bankroll=100_000,
                n_trades=50,
                signals_agree_pct=0.85,
                kelly_base=-0.1,
            )

    def test_validates_heat_multiplier(self):
        with pytest.raises(ValueError):
            kelly_size(
                p_combined=0.60,
                p_debiased=0.5,
                bankroll=100_000,
                n_trades=50,
                signals_agree_pct=0.85,
                heat_multiplier=-1.0,
            )

    def test_zero_bankroll_returns_zero(self):
        """Zero bankroll should return zero position."""
        pos, _ = kelly_size(
            p_combined=0.60,
            p_debiased=0.5,
            bankroll=0.0,
            n_trades=50,
            signals_agree_pct=0.85,
        )
        assert pos == 0.0
