"""CircuitBreakerState + transition logic.

Pure, frozen-state circuit breaker system. When a breaker fires, trading halts.
All transition functions return new state objects — nothing is mutated.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from p500.risk.constants import (
    BRIER_HALT_THRESHOLD,
    CONSECUTIVE_LOSING_DAYS_HALT,
    DAILY_LOSS_CATASTROPHIC_PCT,
    DAILY_LOSS_HALT_PCT,
    DAILY_LOSS_24H_PCT,
    VIX_HALT_THRESHOLD,
    VIX_RESUME_THRESHOLD,
)

# Breaker names that are considered daily (cleared on reset_daily)
_DAILY_BREAKERS = frozenset({
    "daily_loss_10pct",
    "daily_loss_15pct",
    "daily_loss_20pct",
})


@dataclass(frozen=True)
class CircuitBreakerState:
    """Immutable snapshot of circuit breaker conditions."""

    daily_loss_pct: float = 0.0
    halt_until: Optional[str] = None        # ISO timestamp or None
    consecutive_losing_days: int = 0
    rolling_brier: float = 0.0
    vix_halt: bool = False
    breakers_fired: Tuple[str, ...] = ()    # names of currently active breakers


def update_daily_loss(
    state: CircuitBreakerState,
    loss_pct: float,
) -> CircuitBreakerState:
    """Set the current daily loss percentage. Returns new state."""
    return replace(state, daily_loss_pct=loss_pct)


def update_brier(
    state: CircuitBreakerState,
    new_brier: float,
) -> CircuitBreakerState:
    """Set the rolling Brier score. Returns new state."""
    return replace(state, rolling_brier=new_brier)


def update_losing_days(
    state: CircuitBreakerState,
    day_was_loss: bool,
) -> CircuitBreakerState:
    """Increment or reset consecutive losing day counter. Returns new state."""
    if day_was_loss:
        return replace(
            state,
            consecutive_losing_days=state.consecutive_losing_days + 1,
        )
    return replace(state, consecutive_losing_days=0)


def check_circuit_breakers(
    state: CircuitBreakerState,
    vix: float,
    current_time: str,
) -> Tuple[CircuitBreakerState, List[str]]:
    """Evaluate all breaker rules and return (new_state, fired_breaker_names).

    The halt_until field is set to the latest (most severe) halt time
    among all fired breakers that produce a time-based halt.
    """
    now = datetime.fromisoformat(current_time)
    fired: List[str] = []
    halt_candidates: List[datetime] = []

    # Preserve any existing halt that hasn't expired yet
    if state.halt_until is not None:
        existing_halt = datetime.fromisoformat(state.halt_until)
        if existing_halt > now:
            halt_candidates.append(existing_halt)

    # Rule 1: daily loss > 10% → halt rest of day
    if state.daily_loss_pct > DAILY_LOSS_HALT_PCT:
        fired.append("daily_loss_10pct")
        end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)
        halt_candidates.append(end_of_day)

    # Rule 2: daily loss > 15% → halt 24 hours
    if state.daily_loss_pct > DAILY_LOSS_24H_PCT:
        fired.append("daily_loss_15pct")
        halt_candidates.append(now + timedelta(hours=24))

    # Rule 3: daily loss > 20% → halt 72 hours (catastrophic)
    if state.daily_loss_pct > DAILY_LOSS_CATASTROPHIC_PCT:
        fired.append("daily_loss_20pct")
        halt_candidates.append(now + timedelta(hours=72))

    # Rule 4: VIX halt (hysteresis: fire > 35, clear < 30)
    new_vix_halt = state.vix_halt
    if vix > VIX_HALT_THRESHOLD:
        new_vix_halt = True
    elif vix < VIX_RESUME_THRESHOLD:
        new_vix_halt = False
    # else: stays in current state (hysteresis band)

    if new_vix_halt:
        fired.append("vix_halt")

    # Rule 5: rolling Brier > 0.25 → halt
    if state.rolling_brier > BRIER_HALT_THRESHOLD:
        fired.append("brier_halt")

    # Rule 6: 5 consecutive losing days → halt 24 hours
    if state.consecutive_losing_days >= CONSECUTIVE_LOSING_DAYS_HALT:
        fired.append("consecutive_loss_halt")
        halt_candidates.append(now + timedelta(hours=24))

    # Determine halt_until: use the latest (most severe) halt
    new_halt_until: Optional[str] = None
    if halt_candidates:
        latest = max(halt_candidates)
        new_halt_until = latest.isoformat()

    new_state = replace(
        state,
        halt_until=new_halt_until,
        vix_halt=new_vix_halt,
        breakers_fired=tuple(fired),
    )
    return new_state, fired


def is_halted(
    state: CircuitBreakerState,
    current_time: str,
) -> bool:
    """Check if trading is currently halted for any reason."""
    # Time-based halt
    if state.halt_until is not None:
        now = datetime.fromisoformat(current_time)
        halt_dt = datetime.fromisoformat(state.halt_until)
        if halt_dt > now:
            return True

    # VIX halt (no expiry — stays until VIX drops)
    if state.vix_halt:
        return True

    # Brier halt (stays until Brier improves)
    if state.rolling_brier > BRIER_HALT_THRESHOLD:
        return True

    return False


def reset_daily(state: CircuitBreakerState) -> CircuitBreakerState:
    """Reset daily counters for a new trading day.

    Clears daily_loss_pct and removes daily breaker names from
    breakers_fired. Keeps persistent state: consecutive_losing_days,
    rolling_brier, vix_halt, and any non-daily breakers.
    """
    persistent_breakers = tuple(
        b for b in state.breakers_fired if b not in _DAILY_BREAKERS
    )
    return replace(
        state,
        daily_loss_pct=0.0,
        breakers_fired=persistent_breakers,
    )
