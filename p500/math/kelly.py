"""4-factor Kelly sizing.

Computes position size using four multiplicative factors:
  1. Raw Kelly fraction (edge / odds)
  2. Baker-McHale shrinkage (sample-size correction)
  3. Conviction tier multiplier (signal agreement)
  4. Base fractional Kelly (risk appetite)

An optional heat_multiplier allows temporary scaling.

All functions are pure — no I/O, no mutation.
"""

from __future__ import annotations

MAX_POSITION_FRACTION = 0.05  # 5% per-trade cap


def _validate_probability(value: float, name: str, *, allow_zero: bool = True, allow_one: bool = True) -> None:
    """Validate that a value is a valid probability in [0, 1] (or strict subsets)."""
    low = 0.0
    high = 1.0
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    if not allow_zero and value <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value}")
    if not allow_one and value >= 1.0:
        raise ValueError(f"{name} must be < 1, got {value}")


def raw_kelly(p_combined: float, p_debiased: float) -> float:
    """Compute the raw Kelly fraction.

    Uses standard Kelly formula: (p * b - q) / b
    where b = odds implied by p_debiased = (1 - p_debiased) / p_debiased
    and q = 1 - p_combined.

    Args:
        p_combined: Combined probability estimate from ensemble model.
                    Must be in [0, 1].
        p_debiased: Debiased market probability used to derive odds.
                    Must be in (0, 1) — extremes would produce
                    infinite or zero odds.

    Returns:
        Raw Kelly fraction (can be negative for negative edge).
    """
    _validate_probability(p_combined, "p_combined")
    _validate_probability(p_debiased, "p_debiased", allow_zero=False, allow_one=False)

    b = (1.0 - p_debiased) / p_debiased  # implied odds
    q = 1.0 - p_combined
    return (p_combined * b - q) / b


def baker_mchale_shrinkage(n_trades: int) -> float:
    """Compute Baker-McHale shrinkage factor.

    Formula: n / (n + 1)

    Shrinks Kelly fraction toward zero when trade history is small,
    approaching 1.0 as sample size grows.

    Args:
        n_trades: Number of historical trades. Must be >= 0.

    Returns:
        Shrinkage multiplier in [0, 1).
    """
    if n_trades < 0:
        raise ValueError(f"n_trades must be >= 0, got {n_trades}")
    return n_trades / (n_trades + 1)


def conviction_tier(signals_agree_pct: float) -> tuple[str, float]:
    """Assign conviction tier based on signal agreement percentage.

    Tiers:
        A (1.0): signals_agree_pct >= 80%
        B (0.5): signals_agree_pct >= 50%
        C (0.25): otherwise

    Args:
        signals_agree_pct: Fraction of signals in agreement, in [0, 1].

    Returns:
        Tuple of (tier_label, tier_multiplier).
    """
    _validate_probability(signals_agree_pct, "signals_agree_pct")

    if signals_agree_pct >= 0.80:
        return ("A", 1.0)
    if signals_agree_pct >= 0.50:
        return ("B", 0.5)
    return ("C", 0.25)


def kelly_size(
    p_combined: float,
    p_debiased: float,
    bankroll: float,
    n_trades: int,
    signals_agree_pct: float,
    kelly_base: float = 0.25,
    heat_multiplier: float = 1.0,
) -> tuple[float, dict[str, object]]:
    """Compute dollar position size using 4-factor Kelly.

    Formula:
        final_fraction = raw_kelly * bm_shrinkage * tier_mult
                         * kelly_base * heat_multiplier
        position_size = min(final_fraction * bankroll, 0.05 * bankroll)

    Negative edge (raw_kelly <= 0) short-circuits to position_size = 0.

    Args:
        p_combined: Combined probability estimate, [0, 1].
        p_debiased: Debiased market probability, (0, 1).
        bankroll: Total available capital in USD. Must be >= 0.
        n_trades: Number of historical trades. Must be >= 0.
        signals_agree_pct: Fraction of signals in agreement, [0, 1].
        kelly_base: Fractional Kelly multiplier (default 0.25). Must be >= 0.
        heat_multiplier: Temporary scaling factor (default 1.0). Must be >= 0.

    Returns:
        Tuple of (position_size_usd, audit_dict).
    """
    if bankroll < 0:
        raise ValueError(f"bankroll must be >= 0, got {bankroll}")
    if kelly_base < 0:
        raise ValueError(f"kelly_base must be >= 0, got {kelly_base}")
    if heat_multiplier < 0:
        raise ValueError(f"heat_multiplier must be >= 0, got {heat_multiplier}")

    rk = raw_kelly(p_combined, p_debiased)
    bm = baker_mchale_shrinkage(n_trades)
    tier, tier_mult = conviction_tier(signals_agree_pct)

    # Negative edge → no position
    if rk <= 0:
        return (
            0.0,
            {
                "raw_kelly": rk,
                "bm_shrinkage": bm,
                "tier": tier,
                "tier_mult": tier_mult,
                "kelly_base": kelly_base,
                "heat_multiplier": heat_multiplier,
                "final_fraction": 0.0,
                "position_size": 0.0,
            },
        )

    final_fraction = rk * bm * tier_mult * kelly_base * heat_multiplier
    position_size = min(final_fraction * bankroll, MAX_POSITION_FRACTION * bankroll)

    return (
        position_size,
        {
            "raw_kelly": rk,
            "bm_shrinkage": bm,
            "tier": tier,
            "tier_mult": tier_mult,
            "kelly_base": kelly_base,
            "heat_multiplier": heat_multiplier,
            "final_fraction": final_fraction,
            "position_size": position_size,
        },
    )
