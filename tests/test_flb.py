"""Tests for favorite-longshot bias debiasing module."""

from __future__ import annotations

import pytest

from p500.math.flb import flb_debias


class TestFlbDebias:
    def test_midpoint_fixed_point(self) -> None:
        """0.5 is a fixed point for all alpha values."""
        assert flb_debias(0.5, alpha=1.0) == pytest.approx(0.5)
        assert flb_debias(0.5, alpha=1.10) == pytest.approx(0.5)
        assert flb_debias(0.5, alpha=1.30) == pytest.approx(0.5)

    def test_identity_at_alpha_one(self) -> None:
        """When alpha=1.0, the function is the identity."""
        for p in [0.1, 0.25, 0.5, 0.75, 0.9]:
            assert flb_debias(p, alpha=1.0) == pytest.approx(p)

    def test_favorites_shift_up(self) -> None:
        """Favorites (p > 0.5) shift further from 0.5 (upward) under FLB correction.

        The formula p^alpha / (p^alpha + (1-p)^alpha) with alpha > 1
        amplifies the majority side, reflecting that markets underprice
        favorites due to FLB.
        """
        for p in [0.6, 0.7, 0.8, 0.9]:
            debiased = flb_debias(p, alpha=1.10)
            assert debiased > p, f"Expected {debiased} > {p} for favorite"

    def test_longshots_shift_down(self) -> None:
        """Longshots (p < 0.5) shift further from 0.5 (downward) under FLB correction.

        The formula reflects that markets overprice longshots, so the
        true probability is even lower.
        """
        for p in [0.1, 0.2, 0.3, 0.4]:
            debiased = flb_debias(p, alpha=1.10)
            assert debiased < p, f"Expected {debiased} < {p} for longshot"

    def test_symmetry(self) -> None:
        """flb_debias(p) + flb_debias(1-p) = 1.0 for any alpha."""
        for p in [0.1, 0.2, 0.3, 0.4]:
            result = flb_debias(p, alpha=1.15) + flb_debias(1.0 - p, alpha=1.15)
            assert result == pytest.approx(1.0)

    def test_default_alpha(self) -> None:
        """Default alpha is 1.10."""
        assert flb_debias(0.3) == pytest.approx(flb_debias(0.3, alpha=1.10))

    def test_output_in_unit_interval(self) -> None:
        """Output is always in (0, 1)."""
        for p in [0.01, 0.1, 0.5, 0.9, 0.99]:
            result = flb_debias(p, alpha=1.20)
            assert 0.0 < result < 1.0

    def test_invalid_p_zero_raises(self) -> None:
        with pytest.raises(ValueError, match="p_market"):
            flb_debias(0.0)

    def test_invalid_p_one_raises(self) -> None:
        with pytest.raises(ValueError, match="p_market"):
            flb_debias(1.0)

    def test_invalid_p_negative_raises(self) -> None:
        with pytest.raises(ValueError, match="p_market"):
            flb_debias(-0.1)

    def test_invalid_p_above_one_raises(self) -> None:
        with pytest.raises(ValueError, match="p_market"):
            flb_debias(1.5)

    def test_invalid_alpha_below_one_raises(self) -> None:
        with pytest.raises(ValueError, match="alpha"):
            flb_debias(0.5, alpha=0.9)

    def test_invalid_alpha_above_cap_raises(self) -> None:
        with pytest.raises(ValueError, match="alpha"):
            flb_debias(0.5, alpha=1.31)

    def test_alpha_boundary_values_accepted(self) -> None:
        """Alpha at exact boundaries should be accepted."""
        flb_debias(0.5, alpha=1.0)  # lower bound
        flb_debias(0.5, alpha=1.30)  # upper bound
