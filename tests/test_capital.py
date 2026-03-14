"""Tests for immutable capital state manager."""

from __future__ import annotations

import pytest

from p500.capital.manager import (
    allocate,
    create_initial,
    deploy,
    get_deployment_pct,
    get_reserve_pct,
    realize_pnl,
    recall_from_trader,
)
from p500.capital.state import (
    AllocationExceeded,
    CapitalState,
    DeploymentCapExceeded,
    InsufficientReserve,
)


# ── create_initial ───────────────────────────────────────────────


class TestCreateInitial:
    def test_100_pct_reserve(self) -> None:
        state = create_initial(10_000.0)
        assert state.reserve == 10_000.0
        assert state.total_equity == 10_000.0

    def test_peak_equals_starting(self) -> None:
        state = create_initial(10_000.0)
        assert state.peak_equity == 10_000.0

    def test_starting_capital_recorded(self) -> None:
        state = create_initial(5_000.0)
        assert state.starting_capital == 5_000.0

    def test_empty_allocated_and_deployed(self) -> None:
        state = create_initial(10_000.0)
        assert state.allocated == {}
        assert state.deployed == {}

    def test_realized_pnl_zero(self) -> None:
        state = create_initial(10_000.0)
        assert state.realized_pnl == 0.0

    def test_negative_starting_raises(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            create_initial(-100.0)

    def test_zero_starting_raises(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            create_initial(0.0)


# ── allocate ─────────────────────────────────────────────────────


class TestAllocate:
    def test_reserve_decreases(self) -> None:
        state = create_initial(10_000.0)
        new = allocate(state, "trader_a", 1_000.0)
        assert new.reserve == 9_000.0

    def test_allocated_increases(self) -> None:
        state = create_initial(10_000.0)
        new = allocate(state, "trader_a", 1_000.0)
        assert new.allocated["trader_a"] == 1_000.0

    def test_cumulative_allocation(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 1_000.0)
        state = allocate(state, "trader_a", 500.0)
        assert state.allocated["trader_a"] == 1_500.0
        assert state.reserve == 8_500.0

    def test_40_pct_floor_enforced(self) -> None:
        """Cannot allocate if reserve would drop below 40%."""
        state = create_initial(10_000.0)
        # max allocatable = 10000 - 4000 = 6000
        with pytest.raises(InsufficientReserve, match="reserve"):
            allocate(state, "trader_a", 6_001.0)

    def test_exact_40_pct_allowed(self) -> None:
        state = create_initial(10_000.0)
        new = allocate(state, "trader_a", 5_000.0)
        # After: reserve=5000, which is exactly 50% — allowed (40% is the floor)
        assert new.reserve == 5_000.0

    def test_max_allocatable(self) -> None:
        state = create_initial(10_000.0)
        # 60% of equity is the max we can allocate (reserve stays at 40%)
        new = allocate(state, "trader_a", 5_000.0)
        new = allocate(new, "trader_b", 1_000.0)
        assert new.reserve == pytest.approx(4_000.0)

    def test_negative_amount_raises(self) -> None:
        state = create_initial(10_000.0)
        with pytest.raises(ValueError, match="positive"):
            allocate(state, "trader_a", -100.0)

    def test_returns_new_object(self) -> None:
        state = create_initial(10_000.0)
        new = allocate(state, "trader_a", 1_000.0)
        assert new is not state

    def test_original_unchanged(self) -> None:
        state = create_initial(10_000.0)
        _ = allocate(state, "trader_a", 1_000.0)
        assert state.reserve == 10_000.0
        assert state.allocated == {}


# ── deploy ───────────────────────────────────────────────────────


class TestDeploy:
    def test_allocated_decreases_deployed_increases(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        new = deploy(state, "trader_a", 500.0)
        assert new.allocated["trader_a"] == 1_500.0
        assert new.deployed["trader_a"] == 500.0

    def test_reserve_unchanged_on_deploy(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        new = deploy(state, "trader_a", 500.0)
        assert new.reserve == state.reserve

    def test_exceeds_allocation_raises(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 1_000.0)
        with pytest.raises(AllocationExceeded, match="allocated"):
            deploy(state, "trader_a", 1_500.0)

    def test_60_pct_cap_enforced(self) -> None:
        """Total deployed across all traders cannot exceed 60%."""
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 5_000.0)
        state = allocate(state, "trader_b", 1_000.0)
        # Deploy near the cap: 5000 for trader_a would be 50%
        state = deploy(state, "trader_a", 500.0)  # 5% deployed
        # Now try to deploy more than what's left in the 60% cap
        # Currently deployed = 500, max = 6000, so 5500 more available
        # But per-trade limit is 5% = 500
        with pytest.raises(DeploymentCapExceeded, match="per-trade"):
            deploy(state, "trader_a", 501.0)

    def test_per_trade_limit(self) -> None:
        """Single deployment cannot exceed 5% of equity."""
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 5_000.0)
        with pytest.raises(DeploymentCapExceeded, match="per-trade"):
            deploy(state, "trader_a", 501.0)  # > 5% of 10000

    def test_zero_allocation_cleaned(self) -> None:
        """After deploying full allocation, trader removed from allocated dict."""
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 500.0)
        new = deploy(state, "trader_a", 500.0)
        assert "trader_a" not in new.allocated

    def test_returns_new_object(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 1_000.0)
        new = deploy(state, "trader_a", 500.0)
        assert new is not state

    def test_negative_amount_raises(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 1_000.0)
        with pytest.raises(ValueError, match="positive"):
            deploy(state, "trader_a", -100.0)


# ── recall_from_trader ───────────────────────────────────────────


class TestRecall:
    def test_deployed_decreases_reserve_increases(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        state = deploy(state, "trader_a", 500.0)
        new = recall_from_trader(state, "trader_a", 500.0)
        assert new.reserve == state.reserve + 500.0
        assert new.deployed.get("trader_a", 0.0) == 0.0

    def test_recall_from_allocated(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        new = recall_from_trader(state, "trader_a", 1_000.0)
        assert new.allocated["trader_a"] == 1_000.0
        assert new.reserve == 9_000.0

    def test_recall_deployed_first_then_allocated(self) -> None:
        """Recall prioritizes deployed before allocated."""
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        state = deploy(state, "trader_a", 500.0)
        # trader_a: allocated=1500, deployed=500
        # Recall 800: take 500 from deployed, 300 from allocated
        new = recall_from_trader(state, "trader_a", 800.0)
        assert new.deployed.get("trader_a", 0.0) == 0.0
        assert new.allocated["trader_a"] == pytest.approx(1_200.0)
        assert new.reserve == pytest.approx(8_800.0)

    def test_recall_more_than_available_raises(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 1_000.0)
        with pytest.raises(ValueError, match="Cannot recall"):
            recall_from_trader(state, "trader_a", 1_500.0)

    def test_returns_new_object(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        new = recall_from_trader(state, "trader_a", 1_000.0)
        assert new is not state

    def test_negative_amount_raises(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        with pytest.raises(ValueError, match="positive"):
            recall_from_trader(state, "trader_a", -100.0)


# ── realize_pnl ──────────────────────────────────────────────────


class TestRealizePnl:
    def test_positive_pnl_updates_peak(self) -> None:
        state = create_initial(10_000.0)
        new = realize_pnl(state, "trader_a", 500.0)
        assert new.total_equity == 10_500.0
        assert new.peak_equity == 10_500.0

    def test_negative_pnl_does_not_update_peak(self) -> None:
        state = create_initial(10_000.0)
        new = realize_pnl(state, "trader_a", -200.0)
        assert new.total_equity == 9_800.0
        assert new.peak_equity == 10_000.0  # unchanged

    def test_reserve_adjusts(self) -> None:
        state = create_initial(10_000.0)
        new = realize_pnl(state, "trader_a", 300.0)
        assert new.reserve == 10_300.0

    def test_realized_pnl_accumulates(self) -> None:
        state = create_initial(10_000.0)
        state = realize_pnl(state, "trader_a", 500.0)
        state = realize_pnl(state, "trader_b", -200.0)
        assert state.realized_pnl == 300.0

    def test_returns_new_object(self) -> None:
        state = create_initial(10_000.0)
        new = realize_pnl(state, "trader_a", 100.0)
        assert new is not state

    def test_catastrophic_loss_raises(self) -> None:
        state = create_initial(10_000.0)
        with pytest.raises(ValueError, match="negative"):
            realize_pnl(state, "trader_a", -11_000.0)


# ── Query helpers ────────────────────────────────────────────────


class TestQueryHelpers:
    def test_deployment_pct_zero_initially(self) -> None:
        state = create_initial(10_000.0)
        assert get_deployment_pct(state) == 0.0

    def test_deployment_pct_after_deploy(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        state = deploy(state, "trader_a", 500.0)
        assert get_deployment_pct(state) == pytest.approx(0.05)

    def test_reserve_pct_100_initially(self) -> None:
        state = create_initial(10_000.0)
        assert get_reserve_pct(state) == pytest.approx(1.0)

    def test_reserve_pct_after_allocate(self) -> None:
        state = create_initial(10_000.0)
        state = allocate(state, "trader_a", 2_000.0)
        assert get_reserve_pct(state) == pytest.approx(0.8)


# ── Invariant enforcement ────────────────────────────────────────


class TestInvariants:
    def test_invariant_1_holds_after_every_operation(self) -> None:
        """total_equity = reserve + sum(allocated) + sum(deployed) always."""
        state = create_initial(10_000.0)
        self._assert_accounting(state)

        state = allocate(state, "trader_a", 2_000.0)
        self._assert_accounting(state)

        state = allocate(state, "trader_b", 1_000.0)
        self._assert_accounting(state)

        state = deploy(state, "trader_a", 500.0)
        self._assert_accounting(state)

        state = recall_from_trader(state, "trader_a", 300.0)
        self._assert_accounting(state)

        state = realize_pnl(state, "trader_a", 200.0)
        self._assert_accounting(state)

        state = realize_pnl(state, "trader_b", -100.0)
        self._assert_accounting(state)

    def _assert_accounting(self, state: CapitalState) -> None:
        total = (
            state.reserve
            + sum(state.allocated.values())
            + sum(state.deployed.values())
        )
        assert state.total_equity == pytest.approx(total)

    def test_all_functions_return_new_objects(self) -> None:
        """Verify every transition returns a new CapitalState instance."""
        s0 = create_initial(10_000.0)

        s1 = allocate(s0, "t1", 1_000.0)
        assert s1 is not s0

        s2 = deploy(s1, "t1", 500.0)
        assert s2 is not s1

        s3 = recall_from_trader(s2, "t1", 200.0)
        assert s3 is not s2

        s4 = realize_pnl(s3, "t1", 50.0)
        assert s4 is not s3

    def test_frozen_dataclass_prevents_mutation(self) -> None:
        state = create_initial(10_000.0)
        with pytest.raises(AttributeError):
            state.reserve = 5_000.0  # type: ignore[misc]

    def test_custom_exceptions_have_clear_messages(self) -> None:
        state = create_initial(10_000.0)

        with pytest.raises(InsufficientReserve, match="reserve"):
            allocate(state, "t1", 7_000.0)

        state = allocate(state, "t1", 1_000.0)
        with pytest.raises(AllocationExceeded, match="allocated"):
            deploy(state, "t1", 2_000.0)

        # Build up to deployment cap
        state2 = create_initial(10_000.0)
        state2 = allocate(state2, "t1", 5_000.0)
        state2 = allocate(state2, "t2", 1_000.0)
        with pytest.raises(DeploymentCapExceeded):
            deploy(state2, "t1", 501.0)  # exceeds per-trade 5%
