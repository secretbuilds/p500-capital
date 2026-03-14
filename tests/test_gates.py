"""Tests for 6 binary trade gates and aggregator."""

import math

import pytest

from p500.math.gates import (
    all_gates_pass,
    gate_entropy,
    gate_event_filter,
    gate_net_edge,
    gate_signal_agreement,
    gate_stress_test,
    gate_vix,
)


# ---------------------------------------------------------------------------
# gate_net_edge
# ---------------------------------------------------------------------------


class TestGateNetEdge:
    """Tests for the net-edge gate."""

    def test_pass_above_min(self):
        """Edge above min_edge passes."""
        passed, reason = gate_net_edge(edge=0.10, min_edge=0.05)
        assert passed is True
        assert "0.10" in reason

    def test_pass_at_boundary(self):
        """Edge exactly at min_edge passes (>=)."""
        passed, reason = gate_net_edge(edge=0.05, min_edge=0.05)
        assert passed is True

    def test_fail_below_min(self):
        """Edge below min_edge fails."""
        passed, reason = gate_net_edge(edge=0.03, min_edge=0.05)
        assert passed is False
        assert "0.03" in reason

    def test_default_min_edge(self):
        """Default min_edge is 0.05."""
        passed, _ = gate_net_edge(edge=0.05)
        assert passed is True

        passed, _ = gate_net_edge(edge=0.04)
        assert passed is False


# ---------------------------------------------------------------------------
# gate_signal_agreement
# ---------------------------------------------------------------------------


class TestGateSignalAgreement:
    """Tests for the signal-agreement gate."""

    def test_pass_above_threshold(self):
        """Agreement above threshold passes."""
        passed, reason = gate_signal_agreement(signals_agree_pct=0.80, threshold=0.50)
        assert passed is True

    def test_pass_at_boundary(self):
        """Agreement exactly at threshold passes (>=)."""
        passed, _ = gate_signal_agreement(signals_agree_pct=0.50, threshold=0.50)
        assert passed is True

    def test_fail_below_threshold(self):
        """Agreement below threshold fails."""
        passed, reason = gate_signal_agreement(signals_agree_pct=0.30, threshold=0.50)
        assert passed is False

    def test_default_threshold(self):
        """Default threshold is 0.50."""
        passed, _ = gate_signal_agreement(signals_agree_pct=0.50)
        assert passed is True

        passed, _ = gate_signal_agreement(signals_agree_pct=0.49)
        assert passed is False


# ---------------------------------------------------------------------------
# gate_entropy
# ---------------------------------------------------------------------------


class TestGateEntropy:
    """Tests for the entropy gate."""

    def test_p_half_is_max_entropy_fails(self):
        """p=0.5 has maximum normalized entropy (1.0) and should fail."""
        passed, reason = gate_entropy(p_combined=0.5, max_normalized_entropy=0.95)
        assert passed is False
        assert "1.00" in reason  # normalized entropy = 1.0

    def test_low_probability_passes(self):
        """p=0.1 has low normalized entropy and should pass."""
        passed, reason = gate_entropy(p_combined=0.1, max_normalized_entropy=0.95)
        assert passed is True

    def test_high_probability_passes(self):
        """p=0.9 has low normalized entropy and should pass (symmetric)."""
        passed, reason = gate_entropy(p_combined=0.9, max_normalized_entropy=0.95)
        assert passed is True

    def test_boundary_at_max(self):
        """Normalized entropy exactly at max should fail (must be strictly below)."""
        # H(p)/H(0.5) for p=0.5 is exactly 1.0
        # Set max to 1.0 — at boundary, should fail (< not <=)
        passed, _ = gate_entropy(p_combined=0.5, max_normalized_entropy=1.0)
        assert passed is False

    def test_p_zero_passes(self):
        """p=0 has zero entropy, should pass."""
        passed, _ = gate_entropy(p_combined=0.0, max_normalized_entropy=0.95)
        assert passed is True

    def test_p_one_passes(self):
        """p=1 has zero entropy, should pass."""
        passed, _ = gate_entropy(p_combined=1.0, max_normalized_entropy=0.95)
        assert passed is True

    def test_normalized_value_correctness(self):
        """Verify the normalized entropy value for a known probability."""
        # For p=0.1: H(0.1) = -0.1*log2(0.1) - 0.9*log2(0.9)
        # H(0.5) = 1.0
        p = 0.1
        expected_h = -(p * math.log2(p) + (1 - p) * math.log2(1 - p))
        expected_normalized = expected_h / 1.0  # H(0.5) = 1.0
        passed, reason = gate_entropy(p_combined=p, max_normalized_entropy=0.95)
        assert passed is True
        assert f"{expected_normalized:.2f}" in reason


# ---------------------------------------------------------------------------
# gate_vix
# ---------------------------------------------------------------------------


class TestGateVix:
    """Tests for the VIX gate."""

    def test_pass_below_max(self):
        """VIX below max passes."""
        passed, reason = gate_vix(vix=20.0, max_vix=40.0)
        assert passed is True

    def test_fail_above_max(self):
        """VIX above max fails."""
        passed, reason = gate_vix(vix=45.0, max_vix=40.0)
        assert passed is False

    def test_fail_at_boundary(self):
        """VIX exactly at max fails (strict <)."""
        passed, _ = gate_vix(vix=40.0, max_vix=40.0)
        assert passed is False

    def test_default_max_vix(self):
        """Default max_vix is 40.0."""
        passed, _ = gate_vix(vix=39.9)
        assert passed is True

        passed, _ = gate_vix(vix=40.0)
        assert passed is False


# ---------------------------------------------------------------------------
# gate_event_filter
# ---------------------------------------------------------------------------


class TestGateEventFilter:
    """Tests for the event-filter gate."""

    def test_none_always_passes(self):
        """No upcoming event (None) always passes."""
        passed, reason = gate_event_filter(hours_to_event=None, min_hours=2.0)
        assert passed is True
        assert "no event" in reason.lower()

    def test_pass_above_min(self):
        """Hours above min_hours passes."""
        passed, reason = gate_event_filter(hours_to_event=5.0, min_hours=2.0)
        assert passed is True

    def test_pass_at_boundary(self):
        """Hours exactly at min_hours passes (>=)."""
        passed, _ = gate_event_filter(hours_to_event=2.0, min_hours=2.0)
        assert passed is True

    def test_fail_below_min(self):
        """Hours below min_hours fails."""
        passed, reason = gate_event_filter(hours_to_event=1.0, min_hours=2.0)
        assert passed is False

    def test_default_min_hours(self):
        """Default min_hours is 2.0."""
        passed, _ = gate_event_filter(hours_to_event=2.0)
        assert passed is True

        passed, _ = gate_event_filter(hours_to_event=1.5)
        assert passed is False


# ---------------------------------------------------------------------------
# gate_stress_test
# ---------------------------------------------------------------------------


class TestGateStressTest:
    """Tests for the stress-test gate."""

    def test_pass_edge_survives_stress(self):
        """Edge that survives adverse move passes."""
        passed, reason = gate_stress_test(edge=0.10, stress_delta=0.05)
        assert passed is True

    def test_fail_edge_at_stress_delta(self):
        """Edge exactly at stress_delta fails (must be strictly positive after)."""
        passed, reason = gate_stress_test(edge=0.05, stress_delta=0.05)
        assert passed is False

    def test_fail_edge_below_stress_delta(self):
        """Edge below stress_delta fails."""
        passed, reason = gate_stress_test(edge=0.03, stress_delta=0.05)
        assert passed is False

    def test_default_stress_delta(self):
        """Default stress_delta is 0.05."""
        passed, _ = gate_stress_test(edge=0.06)
        assert passed is True

        passed, _ = gate_stress_test(edge=0.05)
        assert passed is False


# ---------------------------------------------------------------------------
# all_gates_pass
# ---------------------------------------------------------------------------


class TestAllGatesPass:
    """Tests for the aggregator that runs all six gates."""

    def test_all_pass_scenario(self):
        """All gates passing returns True with all gates marked passed."""
        all_passed, results = all_gates_pass(
            edge=0.10,
            signals_agree_pct=0.80,
            p_combined=0.10,
            vix=20.0,
            hours_to_event=None,
        )
        assert all_passed is True
        assert len(results) == 6
        for gate_name, passed, reason in results:
            assert passed is True, f"{gate_name} unexpectedly failed: {reason}"

    def test_single_fail_identified(self):
        """When one gate fails, all_passed is False and the gate is identified."""
        all_passed, results = all_gates_pass(
            edge=0.10,
            signals_agree_pct=0.80,
            p_combined=0.10,
            vix=50.0,  # VIX too high
            hours_to_event=None,
        )
        assert all_passed is False

        # Find the VIX gate result
        vix_results = [(name, p, r) for name, p, r in results if "vix" in name.lower()]
        assert len(vix_results) == 1
        assert vix_results[0][1] is False

        # Other gates should still pass
        non_vix = [(name, p, r) for name, p, r in results if "vix" not in name.lower()]
        for gate_name, passed, reason in non_vix:
            assert passed is True, f"{gate_name} unexpectedly failed: {reason}"

    def test_multiple_failures(self):
        """Multiple failing gates are all reported."""
        all_passed, results = all_gates_pass(
            edge=0.02,           # fails net_edge (< 0.05)
            signals_agree_pct=0.30,  # fails signal_agreement (< 0.50)
            p_combined=0.50,     # fails entropy (max entropy)
            vix=50.0,            # fails vix (>= 40)
            hours_to_event=1.0,  # fails event_filter (< 2.0)
        )
        assert all_passed is False
        failed_gates = [name for name, passed, _ in results if not passed]
        # edge=0.02 also fails stress_test since 0.02 - 0.05 < 0
        assert len(failed_gates) == 6

    def test_returns_all_six_gate_names(self):
        """Result list contains exactly 6 entries."""
        _, results = all_gates_pass(
            edge=0.10,
            signals_agree_pct=0.80,
            p_combined=0.10,
            vix=20.0,
            hours_to_event=5.0,
        )
        assert len(results) == 6
        gate_names = [name for name, _, _ in results]
        assert len(set(gate_names)) == 6  # all unique

    def test_custom_thresholds_passed_through(self):
        """Custom thresholds are respected."""
        # With default min_edge=0.05, edge=0.03 fails
        all_passed, _ = all_gates_pass(
            edge=0.03,
            signals_agree_pct=0.80,
            p_combined=0.10,
            vix=20.0,
            hours_to_event=None,
            min_edge=0.02,        # lower threshold
            stress_delta=0.01,    # lower stress
        )
        assert all_passed is True
