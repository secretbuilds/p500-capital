"""Tests for the 9-level position limit hierarchy and RiskEngine."""

from __future__ import annotations

import pytest

from p500.risk.limits import apply_limit_hierarchy
from p500.risk.engine import RiskEngine


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Default inputs that produce a known, generous position size so that
# individual tests can tighten exactly one limit and verify it binds.
_BANKROLL = 10_000.0
_RAW_KELLY = 0.20       # 20% edge -- intentionally high
_BM_SHRINKAGE = 0.95    # nearly fully shrunk
_TIER_MULT = 1.0        # tier A
_KELLY_BASE = 0.25      # quarter Kelly
_HEAT_MULT = 1.0        # GREEN zone

# With defaults: fraction = 0.20 * 0.95 * 1.0 * 0.25 = 0.0475
# raw_size = 0.0475 * 10_000 = 475.00  (below 5% cap of 500)


def _defaults(**overrides):
    """Return a dict of default arguments, with optional overrides."""
    base = dict(
        raw_kelly=_RAW_KELLY,
        bm_shrinkage=_BM_SHRINKAGE,
        tier_mult=_TIER_MULT,
        kelly_base=_KELLY_BASE,
        bankroll=_BANKROLL,
        ticker_exposure=0.0,
        type_exposure=0.0,
        total_deployed_pct=0.0,
        heat_mult=_HEAT_MULT,
    )
    return {**base, **overrides}


def _any_binding(trail: list[str], label: str) -> bool:
    """Return True if any trail entry for *label* contains '(binding)'."""
    return any(label in entry and "(binding)" in entry for entry in trail)


# ---------------------------------------------------------------------------
# Level 1: Raw Kelly = 0 or negative → no position
# ---------------------------------------------------------------------------


class TestRawKellyNegative:
    def test_negative_kelly_returns_zero(self):
        size, trail = apply_limit_hierarchy(**_defaults(raw_kelly=-0.05))
        assert size == 0.0
        assert any("no position" in e for e in trail)

    def test_zero_kelly_returns_zero(self):
        size, trail = apply_limit_hierarchy(**_defaults(raw_kelly=0.0))
        assert size == 0.0


# ---------------------------------------------------------------------------
# Level 5: Heat multiplier = 0 (BLACK zone) → zero position
# ---------------------------------------------------------------------------


class TestHeatMultZero:
    def test_black_zone_returns_zero(self):
        size, trail = apply_limit_hierarchy(**_defaults(heat_mult=0.0))
        assert size == 0.0
        assert any("heat_mult" in e for e in trail)

    def test_partial_heat_reduces(self):
        full_size, _ = apply_limit_hierarchy(**_defaults(heat_mult=1.0))
        half_size, trail = apply_limit_hierarchy(**_defaults(heat_mult=0.5))
        assert half_size == pytest.approx(full_size * 0.5, rel=1e-6)
        assert _any_binding(trail, "heat_mult")


# ---------------------------------------------------------------------------
# Level 6: 5% per-trade cap binding
# ---------------------------------------------------------------------------


class TestPerTradeCap:
    def test_per_trade_cap_binds(self):
        # raw_size would be 0.30 * 0.95 * 1.0 * 0.25 * 10_000 = 712.50
        # 5% cap = 500
        size, trail = apply_limit_hierarchy(**_defaults(raw_kelly=0.30))
        assert size == pytest.approx(500.0, abs=0.01)
        assert _any_binding(trail, "per_trade_cap")

    def test_per_trade_cap_not_binding_when_size_small(self):
        # raw_size = 0.10 * 0.95 * 1.0 * 0.25 * 10_000 = 237.50
        size, trail = apply_limit_hierarchy(**_defaults(raw_kelly=0.10))
        assert size == pytest.approx(237.50, abs=0.01)
        assert not _any_binding(trail, "per_trade_cap")


# ---------------------------------------------------------------------------
# Level 7: 15% per-ticker cap with existing exposure
# ---------------------------------------------------------------------------


class TestPerTickerCap:
    def test_ticker_cap_binds_with_exposure(self):
        # 15% of 10_000 = 1_500.  Existing exposure = 1_200.
        # Available = 300.  raw_size = 475 → capped to 300.
        size, trail = apply_limit_hierarchy(
            **_defaults(ticker_exposure=1_200.0)
        )
        assert size == pytest.approx(300.0, abs=0.01)
        assert _any_binding(trail, "per_ticker_cap")

    def test_ticker_cap_zero_remaining(self):
        # Already at 15% → no room
        size, trail = apply_limit_hierarchy(
            **_defaults(ticker_exposure=1_500.0)
        )
        assert size == 0.0

    def test_ticker_cap_not_binding_without_exposure(self):
        # 15% cap = 1_500, raw_size ~475 → not binding
        size, trail = apply_limit_hierarchy(**_defaults(ticker_exposure=0.0))
        assert not _any_binding(trail, "per_ticker_cap")


# ---------------------------------------------------------------------------
# Level 8: Type budget cap
# ---------------------------------------------------------------------------


class TestTypeBudgetCap:
    def test_type_cap_binds_with_exposure(self):
        # Default type_budget_pct = 0.30 → 3_000.
        # Existing type_exposure = 2_800. Available = 200.
        # raw_size ~475 → capped to 200.
        size, trail = apply_limit_hierarchy(
            **_defaults(type_exposure=2_800.0)
        )
        assert size == pytest.approx(200.0, abs=0.01)
        assert _any_binding(trail, "type_budget_cap")

    def test_type_cap_not_binding(self):
        size, trail = apply_limit_hierarchy(**_defaults(type_exposure=0.0))
        assert not _any_binding(trail, "type_budget_cap")


# ---------------------------------------------------------------------------
# Level 9: 60% deployment cap
# ---------------------------------------------------------------------------


class TestDeploymentCap:
    def test_deployment_cap_binds(self):
        # 60% of 10_000 = 6_000. Already deployed 58% = 5_800.
        # Available = 200.  raw_size ~475 → capped to 200.
        size, trail = apply_limit_hierarchy(
            **_defaults(total_deployed_pct=0.58)
        )
        assert size == pytest.approx(200.0, abs=0.01)
        assert _any_binding(trail, "deployment_cap")

    def test_deployment_cap_zero_remaining(self):
        # Already at 60% → no room
        size, trail = apply_limit_hierarchy(
            **_defaults(total_deployed_pct=0.60)
        )
        assert size == 0.0

    def test_deployment_cap_not_binding(self):
        size, trail = apply_limit_hierarchy(
            **_defaults(total_deployed_pct=0.0)
        )
        assert not _any_binding(trail, "deployment_cap")


# ---------------------------------------------------------------------------
# Full hierarchy: all limits applied in order, verify audit trail completeness
# ---------------------------------------------------------------------------


class TestFullHierarchy:
    def test_all_steps_present_in_trail(self):
        _, trail = apply_limit_hierarchy(**_defaults())
        combined = "\n".join(trail)
        assert "raw_kelly" in combined
        assert "bm_shrinkage" in combined
        assert "tier_mult" in combined
        assert "kelly_base" in combined
        assert "heat_mult" in combined
        assert "per_trade_cap" in combined
        assert "per_ticker_cap" in combined
        assert "type_budget_cap" in combined
        assert "deployment_cap" in combined
        assert "final_size_usd" in combined

    def test_monotonically_decreasing(self):
        """Each step can only reduce or maintain -- never increase."""
        # Use settings where every cap binds progressively
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.40,
            bm_shrinkage=0.90,
            tier_mult=0.50,
            kelly_base=0.25,
            bankroll=10_000.0,
            ticker_exposure=1_300.0,
            type_exposure=2_800.0,
            total_deployed_pct=0.55,
            heat_mult=0.75,
        )
        # Verify the final size is less than or equal to every intermediate cap
        per_trade = 0.05 * 10_000
        per_ticker = max(0.0, 0.15 * 10_000 - 1_300)
        type_budget = max(0.0, 0.30 * 10_000 - 2_800)
        deploy_budget = max(0.0, 0.60 * 10_000 - 5_500)

        assert size <= per_trade
        assert size <= per_ticker
        assert size <= type_budget
        assert size <= deploy_budget

    def test_trail_identifies_single_binding(self):
        """When only per_trade_cap binds, only that label says (binding)."""
        _, trail = apply_limit_hierarchy(**_defaults(raw_kelly=0.30))
        binding_entries = [e for e in trail if "(binding)" in e]
        assert len(binding_entries) == 1
        assert "per_trade_cap" in binding_entries[0]


# ---------------------------------------------------------------------------
# RiskEngine.check_trade
# ---------------------------------------------------------------------------


class TestRiskEngineCheckTrade:
    def setup_method(self):
        self.engine = RiskEngine()

    def _kelly_result(self, **overrides):
        """Build a mock kelly_result tuple."""
        audit = {
            "raw_kelly": 0.20,
            "bm_shrinkage": 0.95,
            "tier": "A",
            "tier_mult": 1.0,
            "kelly_base": 0.25,
            "heat_multiplier": 1.0,
            "final_fraction": 0.0475,
            "position_size": 475.0,
        }
        audit.update(overrides)
        return (audit["position_size"], audit)

    def test_approved_when_positive(self):
        result = self._kelly_result()
        size, trail, approved = self.engine.check_trade(
            kelly_result=result,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )
        assert approved is True
        assert size > 0

    def test_rejected_when_negative_edge(self):
        result = self._kelly_result(raw_kelly=-0.05, position_size=0.0)
        size, trail, approved = self.engine.check_trade(
            kelly_result=result,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )
        assert approved is False
        assert size == 0.0

    def test_rejected_when_fully_deployed(self):
        result = self._kelly_result()
        size, trail, approved = self.engine.check_trade(
            kelly_result=result,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.60,
            heat_mult=1.0,
        )
        assert approved is False
        assert size == 0.0

    def test_returns_audit_trail(self):
        result = self._kelly_result()
        _, trail, _ = self.engine.check_trade(
            kelly_result=result,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )
        assert isinstance(trail, list)
        assert len(trail) > 0


# ---------------------------------------------------------------------------
# RiskEngine.check_circuit_breakers delegation
# ---------------------------------------------------------------------------


class TestRiskEngineCircuitBreakers:
    def test_delegates_to_module(self):
        engine = RiskEngine()
        from p500.risk.circuit_breakers import CircuitBreakerState

        cb = CircuitBreakerState(daily_loss_pct=0.12)
        new_cb, fired = engine.check_circuit_breakers(
            cb, vix=20.0, current_time="2026-03-14T14:00:00+00:00"
        )
        assert "daily_loss_10pct" in fired
        assert new_cb is not cb
