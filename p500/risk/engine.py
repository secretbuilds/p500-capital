"""RiskEngine: enforces all position limits and circuit breakers.

Thin orchestration layer that delegates to ``limits.apply_limit_hierarchy``
for sizing and ``circuit_breakers.check_circuit_breakers`` for halt logic.

All methods are pure -- no I/O, no mutation of engine state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from p500.risk import constants as default_constants
from p500.risk.circuit_breakers import (
    CircuitBreakerState,
    check_circuit_breakers,
)
from p500.risk.limits import apply_limit_hierarchy


@dataclass(frozen=True)
class RiskConstants:
    """Overridable risk constants for testing and tuning."""

    max_deployment_pct: float = default_constants.MAX_DEPLOYMENT_PCT
    min_reserve_pct: float = default_constants.MIN_RESERVE_PCT
    max_per_trade_pct: float = default_constants.MAX_PER_TRADE_PCT
    max_per_ticker_pct: float = default_constants.MAX_PER_TICKER_PCT
    max_single_order_usd: float = default_constants.MAX_SINGLE_ORDER_USD
    vix_halt_threshold: float = default_constants.VIX_HALT_THRESHOLD
    daily_loss_halt_pct: float = default_constants.DAILY_LOSS_HALT_PCT
    drawdown_black_zone_pct: float = default_constants.DRAWDOWN_BLACK_ZONE_PCT


class RiskEngine:
    """Stateless risk engine that enforces position limits and circuit breakers.

    The engine itself holds no mutable state. All state (bankroll, exposure,
    circuit breaker state) is passed in as arguments and returned as new
    values.
    """

    def __init__(self, constants: RiskConstants | None = None) -> None:
        self._constants = constants or RiskConstants()

    @property
    def constants(self) -> RiskConstants:
        """Return the (frozen) risk constants."""
        return self._constants

    def check_trade(
        self,
        kelly_result: tuple[float, dict[str, Any]],
        bankroll: float,
        ticker_exposure: float,
        type_exposure: float,
        total_deployed_pct: float,
        heat_mult: float,
    ) -> tuple[float, list[str], bool]:
        """Run a proposed trade through the full 9-level limit hierarchy.

        Args:
            kelly_result: Tuple of (position_size_usd, audit_dict) from
                ``kelly.kelly_size``.  The audit dict must contain
                ``raw_kelly``, ``bm_shrinkage``, ``tier_mult``, and
                ``kelly_base``.
            bankroll: Total equity in USD.
            ticker_exposure: Current USD exposure to the target ticker.
            type_exposure: Current USD exposure to the contract type.
            total_deployed_pct: Fraction of bankroll currently deployed.
            heat_mult: Heat zone multiplier (1.0=GREEN, 0.0=BLACK).

        Returns:
            Tuple of (approved_size_usd, audit_trail, approved).
            ``approved`` is True when final size > 0.
        """
        _position_size, audit = kelly_result

        raw_kelly = audit["raw_kelly"]
        bm_shrinkage = audit["bm_shrinkage"]
        tier_mult = audit["tier_mult"]
        kelly_base = audit["kelly_base"]

        size, trail = apply_limit_hierarchy(
            raw_kelly=raw_kelly,
            bm_shrinkage=bm_shrinkage,
            tier_mult=tier_mult,
            kelly_base=kelly_base,
            bankroll=bankroll,
            ticker_exposure=ticker_exposure,
            type_exposure=type_exposure,
            total_deployed_pct=total_deployed_pct,
            heat_mult=heat_mult,
        )

        approved = size > 0
        return size, trail, approved

    def check_circuit_breakers(
        self,
        cb_state: CircuitBreakerState,
        vix: float,
        current_time: str,
    ) -> tuple[CircuitBreakerState, list[str]]:
        """Delegate to the circuit breaker module.

        Returns:
            Tuple of (new_cb_state, fired_breaker_names).
        """
        return check_circuit_breakers(cb_state, vix, current_time)
