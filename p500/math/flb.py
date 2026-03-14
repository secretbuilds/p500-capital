"""Favorite-longshot bias debiasing.

Corrects the well-known FLB found in prediction markets where
longshots are overpriced and favorites are underpriced.
"""

from __future__ import annotations


def flb_debias(p_market: float, alpha: float = 1.10) -> float:
    """Apply favorite-longshot bias correction.

    Formula: p^alpha / (p^alpha + (1-p)^alpha)

    This shrinks longshot probabilities (p < 0.5) upward toward 0.5
    and shrinks favorite probabilities (p > 0.5) downward toward 0.5
    when alpha > 1.0. At alpha = 1.0 it is the identity function.

    Args:
        p_market: Raw market probability, must be in (0, 1) exclusive.
        alpha: Bias correction exponent, must be in [1.0, 1.30].

    Returns:
        Debiased probability in (0, 1).

    Raises:
        ValueError: If inputs are out of valid range.
    """
    if not (0.0 < p_market < 1.0):
        raise ValueError(
            f"p_market must be in (0, 1), got {p_market}"
        )
    if not (1.0 <= alpha <= 1.30):
        raise ValueError(
            f"alpha must be in [1.0, 1.30], got {alpha}"
        )

    p_alpha = p_market ** alpha
    q_alpha = (1.0 - p_market) ** alpha
    return p_alpha / (p_alpha + q_alpha)
