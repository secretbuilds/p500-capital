"""9-level position limit hierarchy with audit trail.

Applies limits in order, each one only reducing (never increasing) the
position size. Returns the final size in USD and an audit trail showing
which constraint was binding at each step.

All functions are pure -- no I/O, no mutation.
"""

from __future__ import annotations

from p500.risk.constants import (
    MAX_DEPLOYMENT_PCT,
    MAX_PER_TICKER_PCT,
    MAX_PER_TRADE_PCT,
)


def _fmt(value: float) -> str:
    """Format a dollar amount to two decimal places."""
    return f"{value:.2f}"


def _step(
    label: str,
    current: float,
    cap: float,
    trail: list[str],
) -> float:
    """Apply a single cap, appending to the audit trail.

    If the cap is binding (i.e. cap < current), the position is reduced
    and the trail entry is marked ``(binding)``.  Otherwise the entry
    shows ``(ok)``.

    Returns the new (possibly reduced) position size.
    """
    if cap < current:
        trail.append(f"{label}: {_fmt(current)} -> {_fmt(cap)} (binding)")
        return cap
    trail.append(f"{label}: {_fmt(current)} (ok)")
    return current


def apply_limit_hierarchy(
    raw_kelly: float,
    bm_shrinkage: float,
    tier_mult: float,
    kelly_base: float,
    bankroll: float,
    ticker_exposure: float,
    type_exposure: float,
    total_deployed_pct: float,
    heat_mult: float,
    *,
    type_budget_pct: float = 0.30,
) -> tuple[float, list[str]]:
    """Apply the 9-level position limit hierarchy.

    Each step only reduces, never increases the position size.

    Levels:
        1. Raw Kelly fraction
        2. Baker-McHale shrinkage
        3. Conviction tier multiplier
        4. Base fractional Kelly
        5. Heat (drawdown zone) multiplier
        6. 5% per-trade cap
        7. 15% per-ticker cap (minus existing ticker exposure)
        8. Type budget cap (minus existing type exposure)
        9. 60% deployment cap (minus current deployment)

    Args:
        raw_kelly: Raw Kelly fraction (edge / odds).
        bm_shrinkage: Baker-McHale shrinkage factor in [0, 1).
        tier_mult: Conviction tier multiplier (A=1.0, B=0.5, C=0.25).
        kelly_base: Fractional Kelly base (e.g. 0.25).
        bankroll: Total equity in USD.
        ticker_exposure: Current USD exposure to this ticker.
        type_exposure: Current USD exposure to this contract type.
        total_deployed_pct: Current deployment as fraction of bankroll.
        heat_mult: Heat zone multiplier (1.0=GREEN, 0.0=BLACK).
        type_budget_pct: Maximum fraction of bankroll for a single type
            (default 0.30 = 30%).

    Returns:
        Tuple of (final_position_size_usd, audit_trail).
    """
    trail: list[str] = []

    # --- Level 1: Raw Kelly fraction ----------------------------------
    if raw_kelly <= 0:
        trail.append(f"raw_kelly: {raw_kelly:.6f} <= 0, no position")
        return 0.0, trail

    fraction = raw_kelly
    trail.append(f"raw_kelly: {fraction:.6f}")

    # --- Level 2: Baker-McHale shrinkage ------------------------------
    prev = fraction
    fraction = fraction * bm_shrinkage
    trail.append(
        f"bm_shrinkage: {prev:.6f} * {bm_shrinkage:.4f} = {fraction:.6f}"
    )

    # --- Level 3: Conviction tier multiplier --------------------------
    prev = fraction
    fraction = fraction * tier_mult
    trail.append(
        f"tier_mult: {prev:.6f} * {tier_mult:.4f} = {fraction:.6f}"
    )

    # --- Level 4: Base fractional Kelly -------------------------------
    prev = fraction
    fraction = fraction * kelly_base
    trail.append(
        f"kelly_base: {prev:.6f} * {kelly_base:.4f} = {fraction:.6f}"
    )

    # Convert fraction to USD
    size = fraction * bankroll
    trail.append(f"raw_size_usd: {_fmt(size)}")

    # --- Level 5: Heat multiplier -------------------------------------
    prev_size = size
    size = size * heat_mult
    if heat_mult < 1.0:
        trail.append(
            f"heat_mult: {_fmt(prev_size)} * {heat_mult:.4f}"
            f" = {_fmt(size)} (binding)"
        )
    else:
        trail.append(f"heat_mult: {_fmt(prev_size)} * {heat_mult:.4f} (ok)")

    if size <= 0:
        trail.append("heat_mult reduced to zero, no position")
        return 0.0, trail

    # --- Level 6: 5% per-trade cap ------------------------------------
    per_trade_cap = MAX_PER_TRADE_PCT * bankroll
    size = _step("per_trade_cap", size, per_trade_cap, trail)

    # --- Level 7: 15% per-ticker cap ---------------------------------
    per_ticker_cap = max(0.0, MAX_PER_TICKER_PCT * bankroll - ticker_exposure)
    size = _step("per_ticker_cap", size, per_ticker_cap, trail)

    # --- Level 8: Type budget cap -------------------------------------
    type_budget_cap = max(0.0, type_budget_pct * bankroll - type_exposure)
    size = _step("type_budget_cap", size, type_budget_cap, trail)

    # --- Level 9: 60% deployment cap ----------------------------------
    total_deployed_usd = total_deployed_pct * bankroll
    deployment_cap = max(0.0, MAX_DEPLOYMENT_PCT * bankroll - total_deployed_usd)
    size = _step("deployment_cap", size, deployment_cap, trail)

    # Final floor at zero (defensive)
    size = max(0.0, size)

    trail.append(f"final_size_usd: {_fmt(size)}")
    return size, trail
