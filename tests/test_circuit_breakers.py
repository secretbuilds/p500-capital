"""Tests for circuit breaker state and transition logic."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from p500.risk.circuit_breakers import (
    CircuitBreakerState,
    check_circuit_breakers,
    is_halted,
    reset_daily,
    update_brier,
    update_daily_loss,
    update_losing_days,
)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _now() -> datetime:
    return datetime(2026, 3, 13, 14, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# CircuitBreakerState immutability
# ---------------------------------------------------------------------------


class TestCircuitBreakerStateImmutability:
    """All state transitions must return new objects."""

    def test_frozen_dataclass(self):
        state = CircuitBreakerState()
        with pytest.raises(AttributeError):
            state.daily_loss_pct = 0.5  # type: ignore[misc]

    def test_update_daily_loss_returns_new(self):
        state = CircuitBreakerState()
        new_state = update_daily_loss(state, 0.05)
        assert new_state is not state
        assert state.daily_loss_pct == 0.0

    def test_update_brier_returns_new(self):
        state = CircuitBreakerState()
        new_state = update_brier(state, 0.20)
        assert new_state is not state
        assert state.rolling_brier == 0.0

    def test_update_losing_days_returns_new(self):
        state = CircuitBreakerState()
        new_state = update_losing_days(state, True)
        assert new_state is not state
        assert state.consecutive_losing_days == 0

    def test_reset_daily_returns_new(self):
        state = CircuitBreakerState(daily_loss_pct=0.05)
        new_state = reset_daily(state)
        assert new_state is not state

    def test_check_circuit_breakers_returns_new(self):
        state = CircuitBreakerState(daily_loss_pct=0.12)
        now = _now()
        new_state, _ = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert new_state is not state


# ---------------------------------------------------------------------------
# update_daily_loss
# ---------------------------------------------------------------------------


class TestUpdateDailyLoss:
    def test_sets_loss_pct(self):
        state = update_daily_loss(CircuitBreakerState(), 0.08)
        assert state.daily_loss_pct == 0.08

    def test_accumulates_loss(self):
        state = update_daily_loss(CircuitBreakerState(), 0.08)
        state = update_daily_loss(state, 0.12)
        assert state.daily_loss_pct == 0.12


# ---------------------------------------------------------------------------
# update_brier
# ---------------------------------------------------------------------------


class TestUpdateBrier:
    def test_sets_brier(self):
        state = update_brier(CircuitBreakerState(), 0.18)
        assert state.rolling_brier == 0.18


# ---------------------------------------------------------------------------
# update_losing_days
# ---------------------------------------------------------------------------


class TestUpdateLosingDays:
    def test_increments_on_loss(self):
        state = update_losing_days(CircuitBreakerState(), True)
        assert state.consecutive_losing_days == 1

    def test_resets_on_win(self):
        state = CircuitBreakerState(consecutive_losing_days=3)
        state = update_losing_days(state, False)
        assert state.consecutive_losing_days == 0

    def test_accumulates(self):
        state = CircuitBreakerState()
        for _ in range(5):
            state = update_losing_days(state, True)
        assert state.consecutive_losing_days == 5


# ---------------------------------------------------------------------------
# Breaker rule 1: daily loss > 10% → halt rest of day
# ---------------------------------------------------------------------------


class TestDailyLoss10Pct:
    def test_fires_at_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.11)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_10pct" in fired
        assert new_state.halt_until is not None

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.09)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_10pct" not in fired

    def test_halt_until_end_of_day(self):
        state = CircuitBreakerState(daily_loss_pct=0.11)
        now = _now()
        new_state, _ = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        # Should halt until end of that UTC day
        expected = now.replace(hour=23, minute=59, second=59, microsecond=0)
        assert halt_dt == expected


# ---------------------------------------------------------------------------
# Breaker rule 2: daily loss > 15% → halt 24 hours
# ---------------------------------------------------------------------------


class TestDailyLoss15Pct:
    def test_fires_at_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.16)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_15pct" in fired

    def test_halt_24_hours(self):
        state = CircuitBreakerState(daily_loss_pct=0.16)
        now = _now()
        new_state, _ = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        expected = now + timedelta(hours=24)
        assert halt_dt == expected

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.14)
        now = _now()
        _, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_15pct" not in fired


# ---------------------------------------------------------------------------
# Breaker rule 3: daily loss > 20% → halt 72 hours (catastrophic)
# ---------------------------------------------------------------------------


class TestDailyLoss20Pct:
    def test_fires_at_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.21)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_20pct" in fired

    def test_halt_72_hours(self):
        state = CircuitBreakerState(daily_loss_pct=0.21)
        now = _now()
        new_state, _ = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        expected = now + timedelta(hours=72)
        assert halt_dt == expected

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState(daily_loss_pct=0.19)
        now = _now()
        _, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_20pct" not in fired


# ---------------------------------------------------------------------------
# Breaker rule 4: VIX > 35 → halt until VIX < 30
# ---------------------------------------------------------------------------


class TestVixHalt:
    def test_fires_above_threshold(self):
        state = CircuitBreakerState()
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=36.0, current_time=_iso(now))
        assert "vix_halt" in fired
        assert new_state.vix_halt is True

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState()
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=34.0, current_time=_iso(now))
        assert "vix_halt" not in fired
        assert new_state.vix_halt is False

    def test_clears_when_vix_drops_below_resume(self):
        state = CircuitBreakerState(vix_halt=True)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=29.0, current_time=_iso(now))
        assert "vix_halt" not in fired
        assert new_state.vix_halt is False

    def test_stays_halted_between_thresholds(self):
        """VIX dropped below 35 but still above 30 — stay halted."""
        state = CircuitBreakerState(vix_halt=True)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=32.0, current_time=_iso(now))
        assert "vix_halt" in fired
        assert new_state.vix_halt is True


# ---------------------------------------------------------------------------
# Breaker rule 5: Rolling Brier > 0.25 → halt
# ---------------------------------------------------------------------------


class TestBrierHalt:
    def test_fires_above_threshold(self):
        state = CircuitBreakerState(rolling_brier=0.26)
        now = _now()
        _, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "brier_halt" in fired

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState(rolling_brier=0.24)
        now = _now()
        _, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "brier_halt" not in fired


# ---------------------------------------------------------------------------
# Breaker rule 6: 5 consecutive losing days → halt 24 hours
# ---------------------------------------------------------------------------


class TestConsecutiveLosingDays:
    def test_fires_at_threshold(self):
        state = CircuitBreakerState(consecutive_losing_days=5)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "consecutive_loss_halt" in fired

    def test_halt_24_hours(self):
        state = CircuitBreakerState(consecutive_losing_days=5)
        now = _now()
        new_state, _ = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        expected = now + timedelta(hours=24)
        assert halt_dt == expected

    def test_no_fire_below_threshold(self):
        state = CircuitBreakerState(consecutive_losing_days=4)
        now = _now()
        _, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "consecutive_loss_halt" not in fired


# ---------------------------------------------------------------------------
# is_halted
# ---------------------------------------------------------------------------


class TestIsHalted:
    def test_halted_when_halt_until_future(self):
        future = _now() + timedelta(hours=1)
        state = CircuitBreakerState(halt_until=_iso(future))
        assert is_halted(state, _iso(_now())) is True

    def test_not_halted_when_halt_until_past(self):
        past = _now() - timedelta(hours=1)
        state = CircuitBreakerState(halt_until=_iso(past))
        assert is_halted(state, _iso(_now())) is False

    def test_not_halted_when_halt_until_none(self):
        state = CircuitBreakerState()
        assert is_halted(state, _iso(_now())) is False

    def test_halted_when_vix_halt_active(self):
        state = CircuitBreakerState(vix_halt=True)
        assert is_halted(state, _iso(_now())) is True

    def test_not_halted_when_vix_halt_inactive(self):
        state = CircuitBreakerState(vix_halt=False)
        assert is_halted(state, _iso(_now())) is False

    def test_halted_when_brier_exceeds(self):
        state = CircuitBreakerState(rolling_brier=0.26)
        assert is_halted(state, _iso(_now())) is True

    def test_not_halted_when_brier_ok(self):
        state = CircuitBreakerState(rolling_brier=0.20)
        assert is_halted(state, _iso(_now())) is False


# ---------------------------------------------------------------------------
# reset_daily
# ---------------------------------------------------------------------------


class TestResetDaily:
    def test_clears_daily_loss(self):
        state = CircuitBreakerState(daily_loss_pct=0.12)
        new_state = reset_daily(state)
        assert new_state.daily_loss_pct == 0.0

    def test_keeps_consecutive_losing_days(self):
        state = CircuitBreakerState(
            daily_loss_pct=0.12,
            consecutive_losing_days=3,
        )
        new_state = reset_daily(state)
        assert new_state.consecutive_losing_days == 3

    def test_keeps_rolling_brier(self):
        state = CircuitBreakerState(
            daily_loss_pct=0.12,
            rolling_brier=0.18,
        )
        new_state = reset_daily(state)
        assert new_state.rolling_brier == 0.18

    def test_keeps_vix_halt(self):
        state = CircuitBreakerState(
            daily_loss_pct=0.12,
            vix_halt=True,
        )
        new_state = reset_daily(state)
        assert new_state.vix_halt is True

    def test_clears_daily_breakers_from_fired(self):
        state = CircuitBreakerState(
            daily_loss_pct=0.12,
            breakers_fired=("daily_loss_10pct", "vix_halt"),
        )
        new_state = reset_daily(state)
        # daily breaker cleared, persistent one kept
        assert "daily_loss_10pct" not in new_state.breakers_fired
        assert "vix_halt" in new_state.breakers_fired


# ---------------------------------------------------------------------------
# Multiple breakers fire simultaneously
# ---------------------------------------------------------------------------


class TestMultipleBreakers:
    def test_catastrophic_and_vix(self):
        """20% loss + VIX>35 should fire both breakers, use longest halt."""
        state = CircuitBreakerState(daily_loss_pct=0.21)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=36.0, current_time=_iso(now))
        assert "daily_loss_20pct" in fired
        assert "vix_halt" in fired
        # Halt should be at least 72 hours (the longest time-based halt)
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        expected = now + timedelta(hours=72)
        assert halt_dt >= expected

    def test_all_loss_tiers_fire_uses_worst(self):
        """21% loss fires all 3 loss tiers; halt_until is the longest (72h)."""
        state = CircuitBreakerState(daily_loss_pct=0.21)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        assert "daily_loss_10pct" in fired
        assert "daily_loss_15pct" in fired
        assert "daily_loss_20pct" in fired
        halt_dt = datetime.fromisoformat(new_state.halt_until)
        expected = now + timedelta(hours=72)
        assert halt_dt == expected

    def test_breakers_fired_tuple_recorded(self):
        state = CircuitBreakerState(daily_loss_pct=0.16, rolling_brier=0.30)
        now = _now()
        new_state, fired = check_circuit_breakers(state, vix=20.0, current_time=_iso(now))
        # breakers_fired on state should match the fired list
        assert set(new_state.breakers_fired) == set(fired)
