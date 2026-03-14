"""Tests for piecewise-linear CDF module."""

from __future__ import annotations

import math

import pytest

from p500.math.cdf import PiecewiseCDF, build_cdf, cdf_at, survival_at

# Standard 9 percentile points for a hypothetical distribution
# Values chosen to make interpolation easy to verify
SAMPLE_PERCENTILES: list[tuple[float, float]] = [
    (0.5, 90.0),
    (2.5, 92.0),
    (10.0, 95.0),
    (25.0, 98.0),
    (50.0, 100.0),
    (75.0, 102.0),
    (90.0, 105.0),
    (97.5, 108.0),
    (99.5, 110.0),
]


@pytest.fixture
def sample_cdf() -> PiecewiseCDF:
    return build_cdf(SAMPLE_PERCENTILES)


class TestBuildCdf:
    def test_returns_frozen_dataclass(self, sample_cdf: PiecewiseCDF) -> None:
        assert isinstance(sample_cdf, PiecewiseCDF)
        with pytest.raises(AttributeError):
            sample_cdf.values = (1.0, 2.0)  # type: ignore[misc]

    def test_probabilities_are_fractions(self, sample_cdf: PiecewiseCDF) -> None:
        assert sample_cdf.probabilities[0] == pytest.approx(0.005)
        assert sample_cdf.probabilities[4] == pytest.approx(0.50)
        assert sample_cdf.probabilities[-1] == pytest.approx(0.995)

    def test_values_sorted_ascending(self, sample_cdf: PiecewiseCDF) -> None:
        for i in range(1, len(sample_cdf.values)):
            assert sample_cdf.values[i] >= sample_cdf.values[i - 1]

    def test_wrong_count_raises(self) -> None:
        with pytest.raises(ValueError, match="Expected 9"):
            build_cdf([(0.5, 90.0), (50.0, 100.0)])

    def test_out_of_range_percentile_raises(self) -> None:
        pts = list(SAMPLE_PERCENTILES)
        pts[0] = (-1.0, 89.0)
        with pytest.raises(ValueError, match="out of range"):
            build_cdf(pts)

    def test_non_monotonic_values_raises(self) -> None:
        pts = list(SAMPLE_PERCENTILES)
        # Swap two values to break monotonicity
        pts[3] = (25.0, 106.0)  # higher than the 50th percentile value
        with pytest.raises(ValueError, match="monotonically"):
            build_cdf(pts)

    def test_unsorted_input_is_sorted_by_percentile(self) -> None:
        """Input order shouldn't matter — sorting is internal."""
        shuffled = list(reversed(SAMPLE_PERCENTILES))
        cdf = build_cdf(shuffled)
        assert cdf.values == tuple(v for _, v in SAMPLE_PERCENTILES)


class TestCdfAt:
    def test_exact_known_points(self, sample_cdf: PiecewiseCDF) -> None:
        """F(T) at a known breakpoint equals the percentile fraction."""
        # At value 100.0 (50th percentile) -> F(100) = 0.50
        assert cdf_at(sample_cdf, 100.0) == pytest.approx(0.50)
        # At value 95.0 (10th percentile) -> F(95) = 0.10
        assert cdf_at(sample_cdf, 95.0) == pytest.approx(0.10)

    def test_midpoint_interpolation(self, sample_cdf: PiecewiseCDF) -> None:
        """Midpoint between two breakpoints gives midpoint probability."""
        # Between 50th pct (100.0) and 75th pct (102.0):
        # midpoint value = 101.0
        # expected F = 0.50 + 0.5 * (0.75 - 0.50) = 0.625
        assert cdf_at(sample_cdf, 101.0) == pytest.approx(0.625)

    def test_extrapolation_below_lowest(self, sample_cdf: PiecewiseCDF) -> None:
        assert cdf_at(sample_cdf, 80.0) == 0.0

    def test_extrapolation_above_highest(self, sample_cdf: PiecewiseCDF) -> None:
        assert cdf_at(sample_cdf, 120.0) == 1.0

    def test_at_lowest_value(self, sample_cdf: PiecewiseCDF) -> None:
        """At or below the lowest value, F(T) = 0.0."""
        assert cdf_at(sample_cdf, 90.0) == 0.0

    def test_at_highest_value(self, sample_cdf: PiecewiseCDF) -> None:
        """At or above the highest value, F(T) = 1.0."""
        assert cdf_at(sample_cdf, 110.0) == 1.0

    def test_monotonicity(self, sample_cdf: PiecewiseCDF) -> None:
        """CDF must be monotonically non-decreasing."""
        thresholds = [85.0 + i * 0.5 for i in range(60)]
        values = [cdf_at(sample_cdf, t) for t in thresholds]
        for i in range(1, len(values)):
            assert values[i] >= values[i - 1], (
                f"Non-monotonic at T={thresholds[i]}: "
                f"F({thresholds[i - 1]})={values[i - 1]} > F({thresholds[i]})={values[i]}"
            )

    def test_flat_segment_no_division_by_zero(self) -> None:
        """When adjacent percentile values are equal (flat segment),
        cdf_at should return p_lo without dividing by zero."""
        # Build a CDF where the 25th and 50th percentiles have the SAME value
        flat_percentiles: list[tuple[float, float]] = [
            (0.5, 90.0),
            (2.5, 92.0),
            (10.0, 95.0),
            (25.0, 100.0),   # same value as 50th pct
            (50.0, 100.0),   # flat segment
            (75.0, 102.0),
            (90.0, 105.0),
            (97.5, 108.0),
            (99.5, 110.0),
        ]
        flat_cdf = build_cdf(flat_percentiles)

        # Querying at the flat value should not raise ZeroDivisionError
        result = cdf_at(flat_cdf, 100.0)
        # Should return p_lo (the probability at the 25th percentile = 0.25)
        assert result == pytest.approx(0.25)

    def test_non_finite_threshold_raises(self, sample_cdf: PiecewiseCDF) -> None:
        with pytest.raises(ValueError, match="finite"):
            cdf_at(sample_cdf, float("inf"))
        with pytest.raises(ValueError, match="finite"):
            cdf_at(sample_cdf, float("nan"))


class TestSurvivalAt:
    def test_complement_of_cdf(self, sample_cdf: PiecewiseCDF) -> None:
        for t in [90.0, 95.0, 100.0, 105.0, 110.0]:
            assert survival_at(sample_cdf, t) == pytest.approx(
                1.0 - cdf_at(sample_cdf, t)
            )

    def test_below_lowest_is_one(self, sample_cdf: PiecewiseCDF) -> None:
        assert survival_at(sample_cdf, 80.0) == 1.0

    def test_above_highest_is_zero(self, sample_cdf: PiecewiseCDF) -> None:
        assert survival_at(sample_cdf, 120.0) == 0.0
