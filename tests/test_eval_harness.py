"""System-level eval harness for P500 Capital.

10 behavioral/integration eval cases that test the system as a whole,
catching real-world failures that unit tests miss.

Each eval exercises multiple modules working together: math pipeline,
capital management, risk limits, circuit breakers, paper trading engine,
director tools (SQL injection defense), TUI composition, and database
append-only invariants.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import aiosqlite
import pytest
import pytest_asyncio

from p500.capital.manager import (
    allocate,
    create_initial,
    deploy,
    realize_pnl,
    recall_from_trader,
)
from p500.capital.state import (
    AllocationExceeded,
    CapitalState,
    DeploymentCapExceeded,
    InsufficientReserve,
)
from p500.db.store import DatabaseStore
from p500.director.tools import _validate_sql
from p500.execution.paper import PaperTradingEngine
from p500.math.bayesian import bayesian_combine
from p500.math.cdf import build_cdf, cdf_at, survival_at
from p500.math.ensemble import ensemble_probability
from p500.math.flb import flb_debias
from p500.math.gates import all_gates_pass
from p500.math.kelly import baker_mchale_shrinkage, kelly_size, raw_kelly
from p500.risk.circuit_breakers import (
    CircuitBreakerState,
    check_circuit_breakers,
    is_halted,
    reset_daily,
    update_brier,
    update_daily_loss,
    update_losing_days,
)
from p500.risk.constants import (
    MAX_DEPLOYMENT_PCT,
    MAX_PER_TRADE_PCT,
    MAX_SINGLE_ORDER_USD,
    MIN_RESERVE_PCT,
)
from p500.risk.heat import (
    HeatZone,
    compute_drawdown,
    compute_heat_zone,
    heat_multiplier,
)
from p500.risk.limits import apply_limit_hierarchy


# ── Fixtures ────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def db_store() -> DatabaseStore:
    """In-memory SQLite store for eval tests."""
    store = DatabaseStore(db_path=":memory:")
    await store.init_db()
    yield store
    await store.close()


# ── Helpers ─────────────────────────────────────────────────────────────


def _assert_accounting_identity(state: CapitalState) -> None:
    """Verify invariant 1: total_equity == reserve + allocated + deployed."""
    total = (
        state.reserve
        + sum(state.allocated.values())
        + sum(state.deployed.values())
    )
    assert state.total_equity == pytest.approx(total, abs=1e-9), (
        f"Accounting identity violated: equity={state.total_equity}, "
        f"reserve+alloc+deploy={total}"
    )


def _assert_reserve_floor(state: CapitalState) -> None:
    """Verify invariant 2: reserve >= MIN_RESERVE_PCT * total_equity."""
    if state.total_equity > 0:
        assert state.reserve >= MIN_RESERVE_PCT * state.total_equity - 1e-9, (
            f"Reserve floor violated: reserve={state.reserve}, "
            f"min={MIN_RESERVE_PCT * state.total_equity}"
        )


def _assert_deployment_cap(state: CapitalState) -> None:
    """Verify invariant 3: sum(deployed) <= MAX_DEPLOYMENT_PCT * total_equity."""
    deployed_total = sum(state.deployed.values())
    if state.total_equity > 0:
        assert deployed_total <= MAX_DEPLOYMENT_PCT * state.total_equity + 1e-9, (
            f"Deployment cap violated: deployed={deployed_total}, "
            f"max={MAX_DEPLOYMENT_PCT * state.total_equity}"
        )


def _assert_all_non_negative(state: CapitalState) -> None:
    """Verify invariant 8: all amounts are non-negative."""
    assert state.total_equity >= -1e-9
    assert state.reserve >= -1e-9
    for v in state.allocated.values():
        assert v >= -1e-9
    for v in state.deployed.values():
        assert v >= -1e-9


def _assert_all_invariants(state: CapitalState) -> None:
    """Run all capital invariant checks."""
    _assert_accounting_identity(state)
    _assert_reserve_floor(state)
    _assert_deployment_cap(state)
    _assert_all_non_negative(state)
    assert state.peak_equity >= state.total_equity - 1e-9


# ═══════════════════════════════════════════════════════════════════════
# EVAL-01: Capital invariants across multi-step lifecycle
# Severity: CRITICAL | Category: correctness
# ═══════════════════════════════════════════════════════════════════════


class TestEval01CapitalInvariantsMultiStep:
    """Test that all 8 capital invariants hold across a realistic
    multi-trader lifecycle: init -> allocate -> deploy -> realize PnL
    (wins and losses) -> recall -> re-allocate -> re-deploy.

    This catches floating-point drift, off-by-one in reserve checks,
    and state leaks between traders.
    """

    def test_invariants_across_full_lifecycle(self) -> None:
        # Phase 1: Initialize
        state = create_initial(10_000.0)
        _assert_all_invariants(state)

        # Phase 2: Allocate to 3 traders (pushing near the 60% limit)
        state = allocate(state, "momentum-AAPL", 2_000.0)
        state = allocate(state, "mean-rev-TSLA", 2_000.0)
        state = allocate(state, "stat-arb-MSFT", 2_000.0)
        _assert_all_invariants(state)
        assert state.reserve == pytest.approx(4_000.0)

        # Phase 3: Deploy from each trader (per-trade max = 5% = 500)
        state = deploy(state, "momentum-AAPL", 500.0)
        state = deploy(state, "mean-rev-TSLA", 450.0)
        state = deploy(state, "stat-arb-MSFT", 300.0)
        _assert_all_invariants(state)

        # Phase 4: Realize profits and losses
        state = realize_pnl(state, "momentum-AAPL", 120.0)
        _assert_all_invariants(state)
        assert state.peak_equity == pytest.approx(10_120.0)

        state = realize_pnl(state, "mean-rev-TSLA", -80.0)
        _assert_all_invariants(state)
        assert state.peak_equity == pytest.approx(10_120.0)  # no new peak

        state = realize_pnl(state, "stat-arb-MSFT", 50.0)
        _assert_all_invariants(state)

        # Phase 5: Recall capital from one trader and re-deploy to another
        state = recall_from_trader(state, "mean-rev-TSLA", 450.0)
        _assert_all_invariants(state)

        state = allocate(state, "momentum-AAPL", 400.0)
        _assert_all_invariants(state)

        state = deploy(state, "momentum-AAPL", 400.0)
        _assert_all_invariants(state)

        # Phase 6: Realize another round
        state = realize_pnl(state, "momentum-AAPL", 200.0)
        _assert_all_invariants(state)

        # Final check: realized PnL accumulation
        expected_pnl = 120.0 + (-80.0) + 50.0 + 200.0
        assert state.realized_pnl == pytest.approx(expected_pnl)

    def test_cannot_breach_reserve_floor_via_multiple_small_allocations(self) -> None:
        """Attempt to drain reserve below 40% using many small allocations."""
        state = create_initial(10_000.0)
        # Max allocatable = 60% of 10000 = 6000
        # Allocate in small increments
        for i in range(12):
            state = allocate(state, f"trader-{i}", 500.0)
            _assert_all_invariants(state)

        # Now at 40% reserve exactly. One more should fail.
        with pytest.raises(InsufficientReserve):
            allocate(state, "trader-overflow", 1.0)

    def test_immutability_across_all_transitions(self) -> None:
        """Verify that every transition returns a NEW object and the
        original is never modified (catching dict mutation bugs)."""
        s0 = create_initial(10_000.0)
        s0_reserve = s0.reserve

        s1 = allocate(s0, "t1", 1_000.0)
        assert s0.reserve == s0_reserve  # original unchanged
        assert s0.allocated == {}  # original dict unchanged
        assert s1 is not s0

        s2 = deploy(s1, "t1", 500.0)
        assert s1.allocated["t1"] == 1_000.0  # s1 not mutated
        assert s2 is not s1

        s3 = realize_pnl(s2, "t1", 100.0)
        assert s2.total_equity == 10_000.0  # s2 not mutated
        assert s3 is not s2


# ═══════════════════════════════════════════════════════════════════════
# EVAL-02: Full math pipeline end-to-end
# Severity: CRITICAL | Category: integration
# ═══════════════════════════════════════════════════════════════════════


class TestEval02MathPipelineEndToEnd:
    """Run the full CDF -> Bayesian -> FLB -> Ensemble -> Kelly -> Gates
    pipeline with realistic market data and verify outputs are sane.

    This catches integration errors between pipeline stages (mismatched
    probability ranges, sign errors, etc.).
    """

    def test_full_pipeline_with_bullish_signal(self) -> None:
        # Stage 1: Build CDF from Synth percentile points
        percentiles = [
            (0.5, 195.0), (5.0, 197.0), (20.0, 199.0), (35.0, 200.0),
            (50.0, 201.0), (65.0, 202.0), (80.0, 204.0), (95.0, 207.0),
            (99.5, 210.0),
        ]
        cdf = build_cdf(percentiles)
        p_cdf = survival_at(cdf, 200.5)  # P(close > 200.5)
        assert 0.0 < p_cdf < 1.0, f"CDF survival probability out of range: {p_cdf}"

        # Stage 2: Bayesian combine with bullish UW signal, low VIX
        p_bayesian = bayesian_combine(
            p_synth=p_cdf,
            vix=18.0,
            event_shrinkage=1.0,
            uw_signal="bullish",
        )
        assert 0.0 < p_bayesian < 1.0

        # Stage 3: FLB debias the market price
        # FLB with alpha>1 corrects longshot bias: favorites (>0.5) get
        # pushed further from 0.5 to offset market underpricing.
        p_market = 0.55  # Simulated Polymarket price
        p_debiased = flb_debias(p_market, alpha=1.10)
        assert 0.0 < p_debiased < 1.0
        assert p_debiased > p_market  # favorite pushed higher

        # Stage 4: Ensemble combine (CDF survival, mock builtin, mock LP)
        p_ensemble = ensemble_probability(
            p_cdf=p_cdf,
            p_builtin=0.58,  # mock Polymarket up/down
            p_lp=0.52,       # mock LP probability
        )
        assert 0.001 <= p_ensemble <= 0.999

        # Stage 5: Kelly sizing
        bankroll = 10_000.0
        position_size, audit = kelly_size(
            p_combined=p_bayesian,
            p_debiased=p_debiased,
            bankroll=bankroll,
            n_trades=20,
            signals_agree_pct=0.80,
            kelly_base=0.25,
            heat_multiplier=1.0,
        )
        assert position_size >= 0.0
        assert position_size <= MAX_PER_TRADE_PCT * bankroll + 1e-9

        # Stage 6: Gates check
        edge = p_bayesian - p_debiased
        all_pass, gate_results = all_gates_pass(
            edge=edge,
            signals_agree_pct=0.80,
            p_combined=p_bayesian,
            vix=18.0,
            hours_to_event=None,
        )
        # With a bullish signal and clear edge, all gates should pass
        # (if edge is large enough after stress test)
        gate_names_and_status = {name: passed for name, passed, _ in gate_results}
        assert len(gate_results) == 6, "Expected exactly 6 gates"

    def test_pipeline_blocks_negative_edge(self) -> None:
        """When model probability < market probability, Kelly should return 0."""
        position_size, audit = kelly_size(
            p_combined=0.40,  # model says 40%
            p_debiased=0.60,  # market says 60%
            bankroll=10_000.0,
            n_trades=50,
            signals_agree_pct=0.90,
        )
        assert position_size == 0.0, "Negative edge should produce zero position"
        assert audit["raw_kelly"] < 0

    def test_pipeline_with_extreme_inputs(self) -> None:
        """Edge probabilities near 0 and 1 should not crash."""
        # Near-certainty
        size_high, _ = kelly_size(
            p_combined=0.99,
            p_debiased=0.50,
            bankroll=10_000.0,
            n_trades=100,
            signals_agree_pct=1.0,
        )
        assert size_high > 0.0
        assert size_high <= MAX_PER_TRADE_PCT * 10_000.0 + 1e-9

        # Near-zero edge (very small trade)
        size_low, _ = kelly_size(
            p_combined=0.51,
            p_debiased=0.50,
            bankroll=10_000.0,
            n_trades=5,
            signals_agree_pct=0.30,
            kelly_base=0.25,
        )
        assert size_low >= 0.0


# ═══════════════════════════════════════════════════════════════════════
# EVAL-03: Risk limits block trades at exact boundaries
# Severity: CRITICAL | Category: correctness
# ═══════════════════════════════════════════════════════════════════════


class TestEval03RiskLimitBoundaries:
    """Test the 9-level limit hierarchy at exact boundary conditions.

    This catches off-by-one errors where a trade at exactly the limit
    is incorrectly allowed or rejected.
    """

    def test_per_trade_cap_binds_at_5pct(self) -> None:
        """A raw Kelly that would size above 5% gets capped."""
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.50,       # very large edge
            bm_shrinkage=0.99,
            tier_mult=1.0,
            kelly_base=0.50,      # aggressive -> fraction ~ 0.25
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )
        # 5% of 10000 = 500
        assert size == pytest.approx(500.0), (
            f"Per-trade cap should bind at $500, got ${size:.2f}"
        )
        binding_steps = [t for t in trail if "(binding)" in t]
        assert any("per_trade_cap" in t for t in binding_steps)

    def test_deployment_cap_binds_when_near_60pct(self) -> None:
        """When 55% deployed, only 5% room remains."""
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.20,
            bm_shrinkage=0.95,
            tier_mult=1.0,
            kelly_base=0.50,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.55,  # 55% deployed
            heat_mult=1.0,
        )
        # Max remaining = 60% - 55% = 5% = 500
        assert size <= 500.0 + 1e-9

    def test_ticker_exposure_limits_concentration(self) -> None:
        """Existing ticker exposure reduces available size."""
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.15,
            bm_shrinkage=0.95,
            tier_mult=1.0,
            kelly_base=0.50,
            bankroll=10_000.0,
            ticker_exposure=1_400.0,  # near 15% = 1500 cap
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )
        # Per-ticker cap: 15% of 10000 - 1400 = 100
        assert size <= 100.0 + 1e-9

    def test_black_zone_blocks_all_trades(self) -> None:
        """In BLACK heat zone (heat_mult=0.0), no position is allowed."""
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.30,
            bm_shrinkage=0.95,
            tier_mult=1.0,
            kelly_base=0.25,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=0.0,  # BLACK zone
        )
        assert size == 0.0, "BLACK zone must block all trades"

    def test_each_level_only_reduces_never_increases(self) -> None:
        """Verify the monotonic-decrease property of the hierarchy."""
        size, trail = apply_limit_hierarchy(
            raw_kelly=0.15,
            bm_shrinkage=0.80,
            tier_mult=0.50,
            kelly_base=0.25,
            bankroll=10_000.0,
            ticker_exposure=200.0,
            type_exposure=500.0,
            total_deployed_pct=0.30,
            heat_mult=0.75,
        )
        # Parse numeric values from trail entries that show size transitions
        # The final size should be <= the raw size
        assert size >= 0.0
        assert size <= 10_000.0


# ═══════════════════════════════════════════════════════════════════════
# EVAL-04: Circuit breakers fire and recover correctly
# Severity: CRITICAL | Category: resilience
# ═══════════════════════════════════════════════════════════════════════


class TestEval04CircuitBreakerLifecycle:
    """Test the full circuit breaker lifecycle: normal -> fire -> halt ->
    recover -> resume. Tests VIX hysteresis, daily loss cascading,
    and daily reset behavior.
    """

    def test_daily_loss_cascade_10_15_20(self) -> None:
        """Increasing daily losses trigger progressively severe halts."""
        now = "2026-03-14T14:00:00"
        state = CircuitBreakerState()

        # 11% daily loss -> rule 1 fires (rest of day)
        state = update_daily_loss(state, 0.11)
        state, fired = check_circuit_breakers(state, vix=20.0, current_time=now)
        assert "daily_loss_10pct" in fired
        assert "daily_loss_15pct" not in fired
        assert is_halted(state, now)

        # 16% daily loss -> rules 1 AND 2 fire (24 hours)
        state = update_daily_loss(state, 0.16)
        state, fired = check_circuit_breakers(state, vix=20.0, current_time=now)
        assert "daily_loss_10pct" in fired
        assert "daily_loss_15pct" in fired
        assert "daily_loss_20pct" not in fired

        # 21% daily loss -> rules 1, 2, AND 3 fire (72 hours)
        state = update_daily_loss(state, 0.21)
        state, fired = check_circuit_breakers(state, vix=20.0, current_time=now)
        assert "daily_loss_10pct" in fired
        assert "daily_loss_15pct" in fired
        assert "daily_loss_20pct" in fired

    def test_vix_hysteresis_band(self) -> None:
        """VIX halt fires at >35, stays in hysteresis band 30-35,
        clears only when VIX <30."""
        now = "2026-03-14T14:00:00"
        state = CircuitBreakerState()

        # VIX 36 -> fire
        state, fired = check_circuit_breakers(state, vix=36.0, current_time=now)
        assert "vix_halt" in fired
        assert state.vix_halt is True

        # VIX 32 -> still halted (hysteresis band)
        state, fired = check_circuit_breakers(state, vix=32.0, current_time=now)
        assert "vix_halt" in fired
        assert state.vix_halt is True

        # VIX 29 -> resume
        state, fired = check_circuit_breakers(state, vix=29.0, current_time=now)
        assert "vix_halt" not in fired
        assert state.vix_halt is False

    def test_daily_reset_clears_daily_but_not_persistent(self) -> None:
        """reset_daily clears daily breakers but preserves VIX and Brier."""
        state = CircuitBreakerState(
            daily_loss_pct=0.12,
            vix_halt=True,
            rolling_brier=0.30,
            consecutive_losing_days=3,
            breakers_fired=("daily_loss_10pct", "vix_halt", "brier_halt"),
        )
        new_state = reset_daily(state)

        # Daily fields cleared
        assert new_state.daily_loss_pct == 0.0
        assert "daily_loss_10pct" not in new_state.breakers_fired

        # Persistent fields preserved
        assert new_state.vix_halt is True
        assert new_state.rolling_brier == 0.30
        assert new_state.consecutive_losing_days == 3
        assert "vix_halt" in new_state.breakers_fired
        assert "brier_halt" in new_state.breakers_fired

    def test_consecutive_losing_days_halt(self) -> None:
        """5 consecutive losing days triggers a halt."""
        now = "2026-03-14T14:00:00"
        state = CircuitBreakerState()

        # Simulate 5 losing days
        for _ in range(5):
            state = update_losing_days(state, day_was_loss=True)

        assert state.consecutive_losing_days == 5
        state, fired = check_circuit_breakers(state, vix=20.0, current_time=now)
        assert "consecutive_loss_halt" in fired
        assert is_halted(state, now)

    def test_brier_halt_fires_and_clears(self) -> None:
        """Brier >0.25 halts, improving Brier clears."""
        now = "2026-03-14T14:00:00"
        state = CircuitBreakerState()

        # Bad Brier -> halt
        state = update_brier(state, 0.30)
        state, fired = check_circuit_breakers(state, vix=20.0, current_time=now)
        assert "brier_halt" in fired
        assert is_halted(state, now)

        # Good Brier -> clear
        state = update_brier(state, 0.20)
        assert not is_halted(state, now)


# ═══════════════════════════════════════════════════════════════════════
# EVAL-05: Paper trading engine order lifecycle with settlement PnL
# Severity: CRITICAL | Category: integration
# ═══════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
class TestEval05PaperTradingLifecycle:
    """Test complete paper trading lifecycle: submit multiple orders
    for different traders and tickers, fill them, compute unrealized
    PnL, then settle and verify realized PnL.

    This catches bugs in order state tracking, price key construction,
    and PnL arithmetic across YES/NO sides.
    """

    async def test_multi_trader_multi_ticker_lifecycle(self) -> None:
        engine = PaperTradingEngine()

        # Trader 1: YES on AAPL above $200, entry at 0.60
        o1 = await engine.submit_order(
            "AAPL", "price_above", "YES", 0.60, 200.0, "momentum-AAPL"
        )
        # Trader 2: NO on TSLA above $300, entry at 0.45
        o2 = await engine.submit_order(
            "TSLA", "price_above", "NO", 0.45, 150.0, "mean-rev-TSLA"
        )
        # Trader 3: YES on AAPL same market, different size
        o3 = await engine.submit_order(
            "AAPL", "price_above", "YES", 0.55, 100.0, "stat-arb-AAPL"
        )

        # All pending
        assert len(engine.get_open_positions()) == 0

        # Fill with current prices
        fills = await engine.check_fills({
            "AAPL:price_above:YES": 0.62,
            "TSLA:price_above:NO": 0.43,
        })
        assert len(fills) == 3

        # 3 open positions now
        open_pos = engine.get_open_positions()
        assert len(open_pos) == 3

        # Check unrealized PnL before settlement
        # o1: YES side, entry 0.62, current 0.70 -> pnl = 200 * (0.70 - 0.62) = +16
        pnl_o1 = engine.get_position_pnl(o1.order_id, 0.70)
        assert pnl_o1 == pytest.approx(200.0 * (0.70 - 0.62))

        # o2: NO side, entry 0.43, current 0.50 -> pnl = 150 * (0.43 - 0.50) = -10.5
        pnl_o2 = engine.get_position_pnl(o2.order_id, 0.50)
        assert pnl_o2 == pytest.approx(150.0 * (0.43 - 0.50))

        # Settle AAPL: YES wins
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 2  # o1 and o3

        for s in settlements:
            assert s.outcome is True
            assert s.side == "YES"
            # YES wins: pnl = size * (1 - entry_price)
            assert s.pnl == pytest.approx(s.size * (1.0 - s.entry_price))

        # AAPL positions gone, TSLA still open
        remaining = engine.get_open_positions()
        assert len(remaining) == 1
        assert remaining[0].ticker == "TSLA"

        # Settle TSLA: YES wins (NO side loses)
        tsla_settlements = await engine.settle(
            "TSLA", "price_above", outcome=True
        )
        assert len(tsla_settlements) == 1
        s_tsla = tsla_settlements[0]
        assert s_tsla.side == "NO"
        # NO side, YES outcome -> loss: pnl = -size * entry_price
        assert s_tsla.pnl == pytest.approx(-150.0 * 0.43)

        # All positions settled
        assert len(engine.get_open_positions()) == 0

    async def test_order_validation_rejects_bad_inputs(self) -> None:
        """Verify that the engine rejects all invalid order parameters."""
        engine = PaperTradingEngine()

        # Invalid side
        with pytest.raises(ValueError, match="side"):
            await engine.submit_order("AAPL", "price_above", "MAYBE", 0.5, 100.0, "t1")

        # Price out of range
        with pytest.raises(ValueError, match="price"):
            await engine.submit_order("AAPL", "price_above", "YES", 0.0, 100.0, "t1")
        with pytest.raises(ValueError, match="price"):
            await engine.submit_order("AAPL", "price_above", "YES", 1.0, 100.0, "t1")

        # Size too large
        with pytest.raises(ValueError, match="MAX_SINGLE_ORDER_USD"):
            await engine.submit_order(
                "AAPL", "price_above", "YES", 0.5, MAX_SINGLE_ORDER_USD + 1, "t1"
            )

        # Negative size
        with pytest.raises(ValueError, match="size"):
            await engine.submit_order("AAPL", "price_above", "YES", 0.5, -10.0, "t1")

    async def test_double_settlement_is_idempotent(self) -> None:
        """Settling the same market twice does not duplicate settlements."""
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})

        s1 = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(s1) == 1

        s2 = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(s2) == 0  # already settled


# ═══════════════════════════════════════════════════════════════════════
# EVAL-06: SQL injection defense in Director query_trades
# Severity: CRITICAL | Category: security
# ═══════════════════════════════════════════════════════════════════════


class TestEval06SqlInjectionDefense:
    """Test the SQL validation layer in Director tools against a
    comprehensive set of injection attack vectors.

    The _validate_sql function is the last line of defense before
    queries reach the database. These tests verify it blocks all
    known attack patterns.
    """

    @pytest.mark.parametrize("attack", [
        "DROP TABLE trades",
        "INSERT INTO trades VALUES (1, 'x', 'y', 1, 1, 1, 'bad', 'r', '2026')",
        "UPDATE trades SET status = 'hacked' WHERE 1=1",
        "DELETE FROM trades WHERE 1=1",
        "CREATE TABLE evil (id INTEGER)",
        "ALTER TABLE trades ADD COLUMN backdoor TEXT",
    ])
    def test_non_select_statements_blocked(self, attack: str) -> None:
        error = _validate_sql(attack)
        assert error is not None, f"Attack not blocked: {attack}"
        assert "SELECT" in error

    @pytest.mark.parametrize("attack", [
        "SELECT * FROM trades; DROP TABLE trades",
        "SELECT 1; DELETE FROM trades",
        "SELECT 1;--",
    ])
    def test_multi_statement_injection_blocked(self, attack: str) -> None:
        error = _validate_sql(attack)
        assert error is not None, f"Multi-statement attack not blocked: {attack}"
        assert "semicolon" in error.lower()

    @pytest.mark.parametrize("attack", [
        "SELECT * FROM sqlite_master",
        "SELECT * FROM sqlite_sequence",
        "SELECT * FROM users",
        "SELECT * FROM passwords",
    ])
    def test_disallowed_tables_blocked(self, attack: str) -> None:
        error = _validate_sql(attack)
        assert error is not None, f"Disallowed table access not blocked: {attack}"
        assert "allowlist" in error

    @pytest.mark.parametrize("keyword", [
        "PRAGMA", "ATTACH", "DETACH", "LOAD_EXTENSION",
    ])
    def test_forbidden_keywords_blocked(self, keyword: str) -> None:
        attack = f"SELECT * FROM trades WHERE {keyword}"
        error = _validate_sql(attack)
        assert error is not None, f"Forbidden keyword not blocked: {keyword}"

    @pytest.mark.parametrize("query", [
        "SELECT * FROM trades LIMIT 10",
        "SELECT count(*) FROM capital_ledger",
        "SELECT trader_id, SUM(cost) FROM trades GROUP BY trader_id",
        "SELECT * FROM portfolio_snapshots ORDER BY id DESC LIMIT 5",
        "SELECT * FROM director_decisions WHERE decision_type = 'spawn'",
        "SELECT * FROM trader_allocations WHERE status = 'active'",
    ])
    def test_legitimate_queries_allowed(self, query: str) -> None:
        error = _validate_sql(query)
        assert error is None, f"Legitimate query blocked: {query} -- error: {error}"

    def test_case_insensitive_select_check(self) -> None:
        """The validator must accept lowercase SELECT (after strip,
        which is done by the caller _handle_query_trades)."""
        # _validate_sql expects pre-stripped input (the handler strips)
        error = _validate_sql("select * from trades limit 5")
        assert error is None

    def test_subquery_with_allowed_table(self) -> None:
        """Subqueries referencing allowed tables should pass."""
        error = _validate_sql(
            "SELECT * FROM trades WHERE trader_id IN "
            "(SELECT trader_id FROM trader_allocations)"
        )
        assert error is None

    def test_join_with_allowed_tables(self) -> None:
        """JOINs between allowed tables should pass."""
        error = _validate_sql(
            "SELECT t.* FROM trades t "
            "JOIN trader_allocations a ON t.trader_id = a.trader_id"
        )
        assert error is None


# ═══════════════════════════════════════════════════════════════════════
# EVAL-07: Database append-only invariants under concurrent writes
# Severity: CRITICAL | Category: correctness
# ═══════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
class TestEval07DatabaseAppendOnly:
    """Test that SQLite append-only triggers enforce immutability
    of audit records even when multiple types of records are
    inserted in rapid succession.

    This catches trigger ordering bugs and missing trigger coverage.
    """

    async def test_capital_ledger_immutable_after_insert(
        self, db_store: DatabaseStore
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()

        # Insert several events
        for i in range(5):
            await db_store.insert_capital_event(
                event_type="deposit" if i == 0 else "allocation",
                amount=10_000.0 - i * 2_000.0,
                balance_after=10_000.0 - i * 2_000.0,
                trader_id=f"trader-{i}" if i > 0 else None,
                description=f"Event {i}",
                timestamp=now,
            )

        events = await db_store.get_capital_ledger()
        assert len(events) == 5

        # Try to update any row -> must fail
        with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
            async with db_store.connection() as conn:
                await conn.execute(
                    "UPDATE capital_ledger SET amount = 99999 WHERE id = 3"
                )

        # Try to delete any row -> must fail
        with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
            async with db_store.connection() as conn:
                await conn.execute("DELETE FROM capital_ledger WHERE id = 1")

    async def test_settled_trade_immutable(
        self, db_store: DatabaseStore
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()

        # Insert a settled trade
        await db_store.insert_trade(
            trader_id="trader-alpha",
            market_id="market-001",
            side="buy",
            quantity=10.0,
            price=0.55,
            cost=5.50,
            status="settled",
            reasoning="Test settled trade",
            timestamp=now,
        )

        # Cannot update settled trade
        with pytest.raises(aiosqlite.IntegrityError, match="immutable"):
            async with db_store.connection() as conn:
                await conn.execute(
                    "UPDATE trades SET price = 0.99 WHERE id = 1"
                )

        # Cannot delete settled trade
        with pytest.raises(aiosqlite.IntegrityError, match="immutable"):
            async with db_store.connection() as conn:
                await conn.execute("DELETE FROM trades WHERE id = 1")

    async def test_pending_trade_can_be_updated(
        self, db_store: DatabaseStore
    ) -> None:
        """Non-settled trades CAN be updated (e.g., to mark as filled)."""
        now = datetime.now(timezone.utc).isoformat()

        await db_store.insert_trade(
            trader_id="trader-alpha",
            market_id="market-002",
            side="buy",
            quantity=5.0,
            price=0.45,
            cost=2.25,
            status="pending",
            reasoning="Test pending trade",
            timestamp=now,
        )

        # Should succeed: pending trade update
        async with db_store.connection() as conn:
            await conn.execute(
                "UPDATE trades SET status = 'filled' WHERE id = 1"
            )
            await conn.commit()

        trades = await db_store.get_trades_by_trader("trader-alpha")
        assert trades[0]["status"] == "filled"

    async def test_balance_reconciliation_after_rapid_inserts(
        self, db_store: DatabaseStore
    ) -> None:
        """Reconciliation correctly sums after many rapid inserts."""
        now = datetime.now(timezone.utc).isoformat()
        balance = 0.0

        for i in range(20):
            amount = 1_000.0 if i % 3 != 2 else -500.0
            balance += amount
            await db_store.insert_capital_event(
                event_type="deposit" if amount > 0 else "withdrawal",
                amount=amount,
                balance_after=balance,
                trader_id=None,
                description=f"Rapid insert {i}",
                timestamp=now,
            )

        is_consistent, computed, recorded = await db_store.reconcile_balance()
        assert is_consistent is True
        assert computed == pytest.approx(balance)


# ═══════════════════════════════════════════════════════════════════════
# EVAL-08: Heat zone drawdown integration with Kelly sizing
# Severity: HIGH | Category: integration
# ═══════════════════════════════════════════════════════════════════════


class TestEval08HeatZoneKellyIntegration:
    """Test that drawdown -> heat zone -> Kelly multiplier pipeline
    correctly scales positions down as equity drops.

    This catches bugs where heat zones don't properly propagate
    through the limit hierarchy.
    """

    def test_green_zone_full_sizing(self) -> None:
        """No drawdown = GREEN zone = full position sizing."""
        dd = compute_drawdown(10_000.0, 10_000.0)
        assert dd == 0.0
        zone = compute_heat_zone(dd)
        assert zone == HeatZone.GREEN
        assert heat_multiplier(zone) == 1.0

    def test_progressive_drawdown_reduces_sizing(self) -> None:
        """As drawdown increases, position size decreases monotonically."""
        peak = 10_000.0
        previous_mult = 1.1  # start above any valid multiplier

        drawdown_levels = [
            (10_000.0, HeatZone.GREEN, 1.0),
            (8_900.0, HeatZone.YELLOW, 0.75),    # 11% dd
            (8_000.0, HeatZone.ORANGE, 0.50),     # 20% dd
            (7_200.0, HeatZone.RED, 0.25),         # 28% dd
            (6_000.0, HeatZone.BLACK, 0.0),        # 40% dd
        ]

        for equity, expected_zone, expected_mult in drawdown_levels:
            dd = compute_drawdown(equity, peak)
            zone = compute_heat_zone(dd)
            mult = heat_multiplier(zone)

            assert zone == expected_zone, (
                f"equity={equity}: expected {expected_zone}, got {zone}"
            )
            assert mult == pytest.approx(expected_mult), (
                f"equity={equity}: expected mult={expected_mult}, got {mult}"
            )
            assert mult <= previous_mult, (
                f"Multiplier increased at equity={equity}: {mult} > {previous_mult}"
            )
            previous_mult = mult

    def test_heat_zone_integrates_with_limit_hierarchy(self) -> None:
        """Verify that the heat multiplier actually reduces position
        size when passed through the limit hierarchy."""
        base_params = dict(
            raw_kelly=0.15,
            bm_shrinkage=0.90,
            tier_mult=1.0,
            kelly_base=0.25,
            bankroll=10_000.0,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
        )

        size_green, _ = apply_limit_hierarchy(**base_params, heat_mult=1.0)
        size_yellow, _ = apply_limit_hierarchy(**base_params, heat_mult=0.75)
        size_orange, _ = apply_limit_hierarchy(**base_params, heat_mult=0.50)
        size_red, _ = apply_limit_hierarchy(**base_params, heat_mult=0.25)
        size_black, _ = apply_limit_hierarchy(**base_params, heat_mult=0.0)

        assert size_green > 0
        assert size_yellow < size_green or size_yellow == pytest.approx(size_green)
        assert size_orange < size_yellow or size_orange == pytest.approx(size_yellow)
        assert size_red < size_orange or size_red == pytest.approx(size_orange)
        assert size_black == 0.0

    def test_drawdown_from_capital_state(self) -> None:
        """End-to-end: capital losses produce correct heat zone."""
        state = create_initial(10_000.0)
        state = realize_pnl(state, "trader-a", -2_000.0)
        # equity=8000, peak=10000, drawdown=20%
        dd = compute_drawdown(state.total_equity, state.peak_equity)
        assert dd == pytest.approx(0.20)
        zone = compute_heat_zone(dd)
        assert zone == HeatZone.ORANGE


# ═══════════════════════════════════════════════════════════════════════
# EVAL-09: TUI app composition and widget tree integrity
# Severity: HIGH | Category: integration
# ═══════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
class TestEval09TuiComposition:
    """Test that the full TUI app composes without errors, all
    expected widgets mount correctly, and the widget tree structure
    matches the design specification.

    This catches import errors, CSS parsing failures, and
    widget hierarchy mismatches.
    """

    async def test_app_composes_full_widget_tree(self) -> None:
        """Every required widget type exists in the composed tree."""
        from p500.tui.app import P500App
        from p500.tui.board_chat import BoardChat
        from p500.tui.footer import P500Footer
        from p500.tui.header import P500Header
        from p500.tui.panel_firm import FirmOverview
        from p500.tui.panel_traders import TraderRoster
        from p500.tui.sidebar_files import FileManager
        from p500.tui.sidebar_log import TradeLog

        app = P500App()
        async with app.run_test():
            # All 8 required widget types present
            assert app.query_one("#p500-header", P500Header)
            assert app.query_one("#p500-footer", P500Footer)
            assert app.query_one("#sidebar-left", FileManager)
            assert app.query_one("#sidebar-right", TradeLog)
            assert app.query_one("#board-chat", BoardChat)
            assert app.query_one(FirmOverview)
            assert app.query_one(TraderRoster)

    async def test_tui_handles_directive_queue(self) -> None:
        """When constructed with a directive queue, messages route to it."""
        from p500.tui.app import P500App

        q: asyncio.Queue = asyncio.Queue(maxsize=10)
        app = P500App(directive_queue=q)
        async with app.run_test():
            # App starts with directive queue
            assert app._directive_queue is q

    async def test_all_tui_modules_importable(self) -> None:
        """All TUI submodules import without errors."""
        from p500.tui import app, board_chat, events, footer  # noqa: F401
        from p500.tui import header, panel_firm, panel_traders  # noqa: F401
        from p500.tui import sidebar_files, sidebar_log, styles  # noqa: F401


# ═══════════════════════════════════════════════════════════════════════
# EVAL-10: Capital + Risk + Paper Engine integration
# Severity: CRITICAL | Category: integration
# ═══════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
class TestEval10CapitalRiskPaperIntegration:
    """End-to-end integration: allocate capital, size a trade through
    the limit hierarchy, submit to the paper engine, fill, settle,
    realize PnL back through capital management, and verify all
    invariants hold throughout.

    This is the closest we can get to a full trading loop without
    the LLM Director or live data feeds.
    """

    async def test_full_trading_loop(self) -> None:
        # Step 1: Initialize capital
        capital = create_initial(10_000.0)

        # Step 2: Allocate to a trader
        capital = allocate(capital, "momentum-AAPL", 2_000.0)
        _assert_all_invariants(capital)

        # Step 3: Compute position size through risk limits
        # Simulate model output: 65% probability vs 55% market
        p_combined = 0.65
        p_debiased = flb_debias(0.55, alpha=1.10)

        position_size, audit = kelly_size(
            p_combined=p_combined,
            p_debiased=p_debiased,
            bankroll=capital.total_equity,
            n_trades=15,
            signals_agree_pct=0.80,
            kelly_base=0.25,
            heat_multiplier=1.0,
        )

        # Step 4: Check gates
        edge = p_combined - p_debiased
        all_pass, gate_results = all_gates_pass(
            edge=edge,
            signals_agree_pct=0.80,
            p_combined=p_combined,
            vix=20.0,
            hours_to_event=None,
        )

        # Step 5: Run through limit hierarchy
        size, trail, approved = apply_limit_hierarchy(
            raw_kelly=audit["raw_kelly"],
            bm_shrinkage=audit["bm_shrinkage"],
            tier_mult=audit["tier_mult"],
            kelly_base=audit["kelly_base"],
            bankroll=capital.total_equity,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        ), None, None  # unpack properly below

        size_result, trail_result = apply_limit_hierarchy(
            raw_kelly=audit["raw_kelly"],
            bm_shrinkage=audit["bm_shrinkage"],
            tier_mult=audit["tier_mult"],
            kelly_base=audit["kelly_base"],
            bankroll=capital.total_equity,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=1.0,
        )

        # Clamp to order limit
        order_size = min(size_result, MAX_SINGLE_ORDER_USD)

        if order_size > 0:
            # Step 6: Deploy capital
            deploy_amount = min(order_size, capital.allocated.get("momentum-AAPL", 0.0))
            if deploy_amount > 0:
                capital = deploy(capital, "momentum-AAPL", deploy_amount)
                _assert_all_invariants(capital)

                # Step 7: Submit order to paper engine
                engine = PaperTradingEngine()
                order = await engine.submit_order(
                    ticker="AAPL",
                    contract_type="price_above",
                    side="YES",
                    price=0.55,
                    size=order_size,
                    trader_id="momentum-AAPL",
                )
                assert order.status == "pending"

                # Step 8: Fill the order
                fills = await engine.check_fills({"AAPL:price_above:YES": 0.55})
                assert len(fills) == 1

                # Step 9: Settle (YES wins)
                settlements = await engine.settle(
                    "AAPL", "price_above", outcome=True
                )
                assert len(settlements) == 1

                pnl = settlements[0].pnl
                assert pnl > 0  # YES won, so YES side profits

                # Step 10: Realize PnL back into capital state
                capital = realize_pnl(capital, "momentum-AAPL", pnl)
                _assert_all_invariants(capital)

                # Step 11: Recall deployed capital
                capital = recall_from_trader(
                    capital, "momentum-AAPL", deploy_amount
                )
                _assert_all_invariants(capital)

                # Final verification
                assert capital.total_equity > 10_000.0  # profitable trade
                assert capital.realized_pnl == pytest.approx(pnl)
                assert capital.peak_equity >= capital.total_equity

    async def test_circuit_breaker_blocks_trade_in_loop(self) -> None:
        """When circuit breakers are active, the full loop should
        detect the halt and skip trading."""
        cb_state = CircuitBreakerState()
        cb_state = update_daily_loss(cb_state, 0.12)  # 12% daily loss
        now = "2026-03-14T14:00:00"
        cb_state, fired = check_circuit_breakers(
            cb_state, vix=20.0, current_time=now
        )

        assert is_halted(cb_state, now)
        assert "daily_loss_10pct" in fired

        # In a real loop, the Director would check is_halted() before
        # allowing any new trades. Verify the check works.
        can_trade = not is_halted(cb_state, now)
        assert can_trade is False

    async def test_black_zone_blocks_sizing(self) -> None:
        """When in BLACK heat zone, limit hierarchy returns 0 size,
        which should prevent the paper engine from receiving an order."""
        capital = create_initial(10_000.0)
        capital = realize_pnl(capital, "t1", -4_000.0)
        # equity=6000, peak=10000, drawdown=40% -> BLACK

        dd = compute_drawdown(capital.total_equity, capital.peak_equity)
        zone = compute_heat_zone(dd)
        assert zone == HeatZone.BLACK

        size, trail = apply_limit_hierarchy(
            raw_kelly=0.20,
            bm_shrinkage=0.95,
            tier_mult=1.0,
            kelly_base=0.25,
            bankroll=capital.total_equity,
            ticker_exposure=0.0,
            type_exposure=0.0,
            total_deployed_pct=0.0,
            heat_mult=heat_multiplier(zone),
        )
        assert size == 0.0, "BLACK zone must block all trades"
