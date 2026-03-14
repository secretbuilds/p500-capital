"""CapitalManager: all capital state transitions.

Every public function is **pure** — it receives a ``CapitalState``,
validates invariants, and returns a brand-new ``CapitalState``.
Nothing is mutated.
"""

from __future__ import annotations

from p500.capital.state import (
    AllocationExceeded,
    CapitalState,
    DeploymentCapExceeded,
    InsufficientReserve,
)
from p500.risk.constants import (
    MAX_DEPLOYMENT_PCT,
    MAX_PER_TRADE_PCT,
    MAX_PER_TRADER_PCT,
    MIN_RESERVE_PCT,
)


# ── Invariant checker ────────────────────────────────────────────


def _check_invariants(state: CapitalState) -> None:
    """Enforce all 8 capital invariants.  Raises ``ValueError`` on violation."""

    sum_allocated = sum(state.allocated.values())
    sum_deployed = sum(state.deployed.values())

    # 1. Accounting identity
    expected = state.reserve + sum_allocated + sum_deployed
    if abs(state.total_equity - expected) > 1e-9:
        msg = (
            f"Invariant 1 violated: total_equity ({state.total_equity:.2f}) "
            f"!= reserve + allocated + deployed ({expected:.2f})"
        )
        raise ValueError(msg)

    # 2. Minimum reserve
    if state.total_equity > 0 and state.reserve < MIN_RESERVE_PCT * state.total_equity - 1e-9:
        msg = (
            f"Invariant 2 violated: reserve ({state.reserve:.2f}) "
            f"< {MIN_RESERVE_PCT:.0%} of equity ({state.total_equity:.2f})"
        )
        raise ValueError(msg)

    # 3. Max deployment
    if state.total_equity > 0 and sum_deployed > MAX_DEPLOYMENT_PCT * state.total_equity + 1e-9:
        msg = (
            f"Invariant 3 violated: deployed ({sum_deployed:.2f}) "
            f"> {MAX_DEPLOYMENT_PCT:.0%} of equity ({state.total_equity:.2f})"
        )
        raise ValueError(msg)

    # 4. Per-trade size — checked at transition time, not here
    #    (individual trade amounts aren't tracked in aggregate state)

    # 5. Per-ticker exposure — checked at transition time when ticker info available
    #    (CapitalState tracks per-trader, not per-ticker)

    # 6. No trader allocation exceeds 50%
    for trader_id, alloc in state.allocated.items():
        total_trader = alloc + state.deployed.get(trader_id, 0.0)
        if state.total_equity > 0 and total_trader > MAX_PER_TRADER_PCT * state.total_equity + 1e-9:
            msg = (
                f"Invariant 6 violated: trader {trader_id} total "
                f"({total_trader:.2f}) > {MAX_PER_TRADER_PCT:.0%} of equity"
            )
            raise ValueError(msg)
    for trader_id, dep in state.deployed.items():
        if trader_id not in state.allocated:
            if state.total_equity > 0 and dep > MAX_PER_TRADER_PCT * state.total_equity + 1e-9:
                msg = (
                    f"Invariant 6 violated: trader {trader_id} deployed "
                    f"({dep:.2f}) > {MAX_PER_TRADER_PCT:.0%} of equity"
                )
                raise ValueError(msg)

    # 7. Peak equity >= total_equity
    if state.peak_equity < state.total_equity - 1e-9:
        msg = (
            f"Invariant 7 violated: peak_equity ({state.peak_equity:.2f}) "
            f"< total_equity ({state.total_equity:.2f})"
        )
        raise ValueError(msg)

    # 8. All amounts non-negative
    if state.total_equity < -1e-9:
        raise ValueError(f"Invariant 8 violated: total_equity ({state.total_equity:.2f}) < 0")
    if state.reserve < -1e-9:
        raise ValueError(f"Invariant 8 violated: reserve ({state.reserve:.2f}) < 0")
    for trader_id, amt in state.allocated.items():
        if amt < -1e-9:
            raise ValueError(
                f"Invariant 8 violated: allocated[{trader_id}] ({amt:.2f}) < 0"
            )
    for trader_id, amt in state.deployed.items():
        if amt < -1e-9:
            raise ValueError(
                f"Invariant 8 violated: deployed[{trader_id}] ({amt:.2f}) < 0"
            )


# ── Pure transition functions ────────────────────────────────────


def create_initial(starting_capital: float) -> CapitalState:
    """Create the initial capital state with 100% in reserve."""
    if starting_capital <= 0:
        raise ValueError(f"starting_capital must be positive, got {starting_capital}")

    state = CapitalState(
        total_equity=starting_capital,
        reserve=starting_capital,
        allocated={},
        deployed={},
        peak_equity=starting_capital,
        starting_capital=starting_capital,
        realized_pnl=0.0,
    )
    _check_invariants(state)
    return state


def allocate(state: CapitalState, trader_id: str, amount: float) -> CapitalState:
    """Move capital from reserve to a trader's allocation.

    Raises ``InsufficientReserve`` if reserve would drop below 40%.
    """
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")

    new_reserve = state.reserve - amount
    if new_reserve < MIN_RESERVE_PCT * state.total_equity - 1e-9:
        raise InsufficientReserve(
            f"Cannot allocate {amount:.2f}: reserve would be {new_reserve:.2f} "
            f"(min {MIN_RESERVE_PCT:.0%} of {state.total_equity:.2f} = "
            f"{MIN_RESERVE_PCT * state.total_equity:.2f})"
        )

    new_allocated = {**state.allocated}
    new_allocated[trader_id] = new_allocated.get(trader_id, 0.0) + amount

    # Check per-trader limit (invariant 6)
    trader_total = new_allocated[trader_id] + state.deployed.get(trader_id, 0.0)
    if trader_total > MAX_PER_TRADER_PCT * state.total_equity + 1e-9:
        raise AllocationExceeded(
            f"Cannot allocate {amount:.2f} to {trader_id}: "
            f"trader total would be {trader_total:.2f} "
            f"(max {MAX_PER_TRADER_PCT:.0%} of {state.total_equity:.2f})"
        )

    new_state = CapitalState(
        total_equity=state.total_equity,
        reserve=new_reserve,
        allocated=new_allocated,
        deployed={**state.deployed},
        peak_equity=state.peak_equity,
        starting_capital=state.starting_capital,
        realized_pnl=state.realized_pnl,
    )
    _check_invariants(new_state)
    return new_state


def deploy(state: CapitalState, trader_id: str, amount: float) -> CapitalState:
    """Move capital from a trader's allocation to deployed.

    Raises ``AllocationExceeded`` if amount exceeds trader's allocation.
    Raises ``DeploymentCapExceeded`` if total deployment would exceed 60%.
    """
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")

    current_allocation = state.allocated.get(trader_id, 0.0)
    if amount > current_allocation + 1e-9:
        raise AllocationExceeded(
            f"Cannot deploy {amount:.2f} for {trader_id}: "
            f"only {current_allocation:.2f} allocated"
        )

    # Check per-trade limit (invariant 4)
    if amount > MAX_PER_TRADE_PCT * state.total_equity + 1e-9:
        raise DeploymentCapExceeded(
            f"Cannot deploy {amount:.2f}: exceeds per-trade limit "
            f"({MAX_PER_TRADE_PCT:.0%} of {state.total_equity:.2f} = "
            f"{MAX_PER_TRADE_PCT * state.total_equity:.2f})"
        )

    new_deployed = {**state.deployed}
    new_deployed[trader_id] = new_deployed.get(trader_id, 0.0) + amount
    sum_deployed = sum(new_deployed.values())

    if sum_deployed > MAX_DEPLOYMENT_PCT * state.total_equity + 1e-9:
        raise DeploymentCapExceeded(
            f"Cannot deploy {amount:.2f}: total deployment would be "
            f"{sum_deployed:.2f} (max {MAX_DEPLOYMENT_PCT:.0%} of "
            f"{state.total_equity:.2f} = {MAX_DEPLOYMENT_PCT * state.total_equity:.2f})"
        )

    new_allocated = {**state.allocated}
    new_allocated[trader_id] = current_allocation - amount
    # Clean up zero allocations
    if abs(new_allocated[trader_id]) < 1e-9:
        del new_allocated[trader_id]

    new_state = CapitalState(
        total_equity=state.total_equity,
        reserve=state.reserve,
        allocated=new_allocated,
        deployed=new_deployed,
        peak_equity=state.peak_equity,
        starting_capital=state.starting_capital,
        realized_pnl=state.realized_pnl,
    )
    _check_invariants(new_state)
    return new_state


def recall_from_trader(
    state: CapitalState, trader_id: str, amount: float
) -> CapitalState:
    """Move capital from deployed/allocated back to reserve.

    First recalls from deployed, then from allocated if needed.
    """
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")

    current_deployed = state.deployed.get(trader_id, 0.0)
    current_allocated = state.allocated.get(trader_id, 0.0)
    total_available = current_deployed + current_allocated

    if amount > total_available + 1e-9:
        raise ValueError(
            f"Cannot recall {amount:.2f} from {trader_id}: "
            f"only {total_available:.2f} available "
            f"(deployed={current_deployed:.2f}, allocated={current_allocated:.2f})"
        )

    # Recall from deployed first, then allocated
    recall_from_deployed = min(amount, current_deployed)
    recall_from_allocated = amount - recall_from_deployed

    new_deployed = {**state.deployed}
    new_allocated = {**state.allocated}

    new_deployed[trader_id] = current_deployed - recall_from_deployed
    if abs(new_deployed[trader_id]) < 1e-9:
        del new_deployed[trader_id]

    new_allocated[trader_id] = current_allocated - recall_from_allocated
    if abs(new_allocated.get(trader_id, 0.0)) < 1e-9:
        new_allocated.pop(trader_id, None)

    new_state = CapitalState(
        total_equity=state.total_equity,
        reserve=state.reserve + amount,
        allocated=new_allocated,
        deployed=new_deployed,
        peak_equity=state.peak_equity,
        starting_capital=state.starting_capital,
        realized_pnl=state.realized_pnl,
    )
    _check_invariants(new_state)
    return new_state


def realize_pnl(
    state: CapitalState, trader_id: str, pnl_amount: float
) -> CapitalState:
    """Adjust total_equity for realized PnL.  Updates peak if new high."""
    new_equity = state.total_equity + pnl_amount
    if new_equity < -1e-9:
        raise ValueError(
            f"PnL of {pnl_amount:.2f} would make equity negative "
            f"({new_equity:.2f})"
        )

    new_peak = max(state.peak_equity, new_equity)
    new_reserve = state.reserve + pnl_amount
    new_realized = state.realized_pnl + pnl_amount

    new_state = CapitalState(
        total_equity=new_equity,
        reserve=new_reserve,
        allocated={**state.allocated},
        deployed={**state.deployed},
        peak_equity=new_peak,
        starting_capital=state.starting_capital,
        realized_pnl=new_realized,
    )
    _check_invariants(new_state)
    return new_state


# ── Query helpers ────────────────────────────────────────────────


def get_deployment_pct(state: CapitalState) -> float:
    """Return fraction of equity currently deployed."""
    if state.total_equity <= 0:
        return 0.0
    return sum(state.deployed.values()) / state.total_equity


def get_reserve_pct(state: CapitalState) -> float:
    """Return fraction of equity held in reserve."""
    if state.total_equity <= 0:
        return 0.0
    return state.reserve / state.total_equity
