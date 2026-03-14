"""Bayesian log-odds fusion of Synth probability with auxiliary signals."""

from __future__ import annotations

import math

UW_LIKELIHOOD_RATIOS: dict[str, float] = {
    "strongly_bullish": 2.80,
    "bullish": 1.571,
    "neutral": 1.0,
    "bearish": 0.636,
    "strongly_bearish": 0.357,
}

_VALID_UW_SIGNALS = frozenset(UW_LIKELIHOOD_RATIOS.keys())


def logit(p: float) -> float:
    """Convert probability to log-odds. Raises ValueError if p not in (0, 1)."""
    if not (0.0 < p < 1.0):
        raise ValueError(f"p must be in (0, 1), got {p}")
    return math.log(p / (1.0 - p))


def sigmoid(x: float) -> float:
    """Convert log-odds to probability. Raises ValueError if x not finite."""
    if not math.isfinite(x):
        raise ValueError(f"x must be finite, got {x}")
    return 1.0 / (1.0 + math.exp(-x))


def _vix_shrinkage(vix: float) -> float:
    """Shrinkage = 1 / (1 + 0.05 * max(0, vix - 18)). 1.0 at VIX <= 18."""
    return 1.0 / (1.0 + 0.05 * max(0.0, vix - 18.0))


def _premarket_gap_lr(premarket_gap_pct: float | None) -> float:
    """Likelihood ratio from pre-market gap. None -> 1.0."""
    if premarket_gap_pct is None:
        return 1.0
    if premarket_gap_pct > 2.0:
        return 1.5
    if premarket_gap_pct > 1.0:
        return 1.3
    if premarket_gap_pct < -2.0:
        return 0.67
    if premarket_gap_pct < -1.0:
        return 0.77
    return 1.0


def bayesian_combine(
    p_synth: float,
    vix: float,
    event_shrinkage: float,
    uw_signal: str,
    premarket_gap_pct: float | None = None,
) -> float:
    """Combine Synth probability with auxiliary signals in log-odds space.

    logit(P_post) = logit(P_synth) + shrinkage * [ln(LR_UW) + ln(LR_premarket)]
    where shrinkage = vix_shrinkage * event_shrinkage.
    """
    if not (0.0 < p_synth < 1.0):
        raise ValueError(f"p_synth must be in (0, 1), got {p_synth}")
    if vix < 0.0:
        raise ValueError(f"vix must be non-negative, got {vix}")
    if not (0.0 <= event_shrinkage <= 1.0):
        raise ValueError(f"event_shrinkage must be in [0, 1], got {event_shrinkage}")
    if uw_signal not in _VALID_UW_SIGNALS:
        raise ValueError(
            f"uw_signal must be one of {sorted(_VALID_UW_SIGNALS)}, got '{uw_signal}'"
        )
    if premarket_gap_pct is not None and not math.isfinite(premarket_gap_pct):
        raise ValueError(f"premarket_gap_pct must be finite or None, got {premarket_gap_pct}")

    shrinkage = _vix_shrinkage(vix) * event_shrinkage
    lr_uw = UW_LIKELIHOOD_RATIOS[uw_signal]
    lr_premarket = _premarket_gap_lr(premarket_gap_pct)

    log_odds_posterior = logit(p_synth) + shrinkage * (
        math.log(lr_uw) + math.log(lr_premarket)
    )
    return sigmoid(log_odds_posterior)
