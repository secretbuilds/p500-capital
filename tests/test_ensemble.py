"""Tests for 3-endpoint ensemble probability combiner."""

import pytest

from p500.math.ensemble import ensemble_probability, DEFAULT_WEIGHTS


# ---------------------------------------------------------------------------
# Default weights
# ---------------------------------------------------------------------------


class TestDefaultWeights:
    """Verify default weight configuration."""

    def test_default_weights_sum_to_one(self):
        """Default weights must sum to 1.0."""
        assert abs(sum(DEFAULT_WEIGHTS.values()) - 1.0) < 1e-9

    def test_default_weights_values(self):
        """Default weights match specification."""
        assert DEFAULT_WEIGHTS == {
            "prediction_percentiles": 0.50,
            "polymarket_up_down": 0.30,
            "lp_probabilities": 0.20,
        }


# ---------------------------------------------------------------------------
# Default-weighted ensemble
# ---------------------------------------------------------------------------


class TestEnsembleDefaultWeights:
    """Tests for ensemble_probability with default weights."""

    def test_equal_inputs_returns_same(self):
        """When all inputs are equal, output equals that value."""
        result = ensemble_probability(0.6, 0.6, 0.6)
        assert abs(result - 0.6) < 1e-9

    def test_weighted_average_correctness(self):
        """Output matches hand-computed weighted average."""
        p_cdf = 0.8
        p_builtin = 0.5
        p_lp = 0.3
        expected = 0.50 * p_cdf + 0.30 * p_builtin + 0.20 * p_lp
        result = ensemble_probability(p_cdf, p_builtin, p_lp)
        assert abs(result - expected) < 1e-9

    def test_different_inputs(self):
        """Verify correct weighting with distinct probabilities."""
        result = ensemble_probability(0.9, 0.7, 0.4)
        expected = 0.50 * 0.9 + 0.30 * 0.7 + 0.20 * 0.4
        assert abs(result - expected) < 1e-9


# ---------------------------------------------------------------------------
# Custom weights
# ---------------------------------------------------------------------------


class TestEnsembleCustomWeights:
    """Tests for ensemble_probability with custom weights."""

    def test_custom_equal_weights(self):
        """Equal weights produce arithmetic mean."""
        weights = {
            "prediction_percentiles": 1 / 3,
            "polymarket_up_down": 1 / 3,
            "lp_probabilities": 1 / 3,
        }
        result = ensemble_probability(0.9, 0.6, 0.3, weights=weights)
        expected = (0.9 + 0.6 + 0.3) / 3.0
        assert abs(result - expected) < 1e-9

    def test_custom_single_dominant_weight(self):
        """A dominant weight makes output track that input."""
        weights = {
            "prediction_percentiles": 0.98,
            "polymarket_up_down": 0.01,
            "lp_probabilities": 0.01,
        }
        result = ensemble_probability(0.7, 0.1, 0.1, weights=weights)
        expected = 0.98 * 0.7 + 0.01 * 0.1 + 0.01 * 0.1
        assert abs(result - expected) < 1e-9

    def test_custom_weights_within_tolerance(self):
        """Weights that sum to 1.0 within tolerance (0.001) are accepted."""
        weights = {
            "prediction_percentiles": 0.50,
            "polymarket_up_down": 0.30,
            "lp_probabilities": 0.2005,
        }
        # Should not raise
        result = ensemble_probability(0.5, 0.5, 0.5, weights=weights)
        assert 0.0 < result < 1.0


# ---------------------------------------------------------------------------
# Bad weights -> ValueError
# ---------------------------------------------------------------------------


class TestEnsembleBadWeights:
    """Tests for weight validation."""

    def test_weights_sum_too_high(self):
        """Weights summing above 1.0 + tolerance raise ValueError."""
        weights = {
            "prediction_percentiles": 0.50,
            "polymarket_up_down": 0.30,
            "lp_probabilities": 0.25,
        }
        with pytest.raises(ValueError, match="sum to 1.0"):
            ensemble_probability(0.5, 0.5, 0.5, weights=weights)

    def test_weights_sum_too_low(self):
        """Weights summing below 1.0 - tolerance raise ValueError."""
        weights = {
            "prediction_percentiles": 0.40,
            "polymarket_up_down": 0.30,
            "lp_probabilities": 0.20,
        }
        with pytest.raises(ValueError, match="sum to 1.0"):
            ensemble_probability(0.5, 0.5, 0.5, weights=weights)

    def test_missing_weight_key(self):
        """Missing a required weight key raises ValueError."""
        weights = {
            "prediction_percentiles": 0.60,
            "polymarket_up_down": 0.40,
        }
        with pytest.raises(ValueError, match="keys"):
            ensemble_probability(0.5, 0.5, 0.5, weights=weights)

    def test_extra_weight_key(self):
        """Extra weight keys raise ValueError."""
        weights = {
            "prediction_percentiles": 0.50,
            "polymarket_up_down": 0.30,
            "lp_probabilities": 0.20,
            "unknown_source": 0.00,
        }
        with pytest.raises(ValueError, match="keys"):
            ensemble_probability(0.5, 0.5, 0.5, weights=weights)


# ---------------------------------------------------------------------------
# Output clamping
# ---------------------------------------------------------------------------


class TestEnsembleClamping:
    """Tests for output clamping to (0.001, 0.999)."""

    def test_clamp_lower_bound(self):
        """All-zero inputs clamp to 0.001."""
        result = ensemble_probability(0.0, 0.0, 0.0)
        assert result == 0.001

    def test_clamp_upper_bound(self):
        """All-one inputs clamp to 0.999."""
        result = ensemble_probability(1.0, 1.0, 1.0)
        assert result == 0.999

    def test_near_zero_clamped(self):
        """Very small weighted average clamps to 0.001."""
        result = ensemble_probability(0.0001, 0.0001, 0.0001)
        assert result == 0.001

    def test_near_one_clamped(self):
        """Very high weighted average clamps to 0.999."""
        result = ensemble_probability(0.9999, 0.9999, 0.9999)
        assert result == 0.999

    def test_mid_value_not_clamped(self):
        """Mid-range values are not affected by clamping."""
        result = ensemble_probability(0.5, 0.5, 0.5)
        assert result == 0.5


# ---------------------------------------------------------------------------
# Invalid probability inputs
# ---------------------------------------------------------------------------


class TestEnsembleInvalidInputs:
    """Tests for input probability validation."""

    def test_p_cdf_below_zero(self):
        with pytest.raises(ValueError, match="p_cdf"):
            ensemble_probability(-0.1, 0.5, 0.5)

    def test_p_cdf_above_one(self):
        with pytest.raises(ValueError, match="p_cdf"):
            ensemble_probability(1.1, 0.5, 0.5)

    def test_p_builtin_below_zero(self):
        with pytest.raises(ValueError, match="p_builtin"):
            ensemble_probability(0.5, -0.1, 0.5)

    def test_p_builtin_above_one(self):
        with pytest.raises(ValueError, match="p_builtin"):
            ensemble_probability(0.5, 1.1, 0.5)

    def test_p_lp_below_zero(self):
        with pytest.raises(ValueError, match="p_lp"):
            ensemble_probability(0.5, 0.5, -0.1)

    def test_p_lp_above_one(self):
        with pytest.raises(ValueError, match="p_lp"):
            ensemble_probability(0.5, 0.5, 1.1)
