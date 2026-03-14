"""Piecewise-linear CDF from Synth percentile points."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class PiecewiseCDF:
    """Immutable piecewise-linear CDF from percentile breakpoints."""

    probabilities: tuple[float, ...]
    values: tuple[float, ...]


def build_cdf(percentiles: list[tuple[float, float]]) -> PiecewiseCDF:
    """Build a PiecewiseCDF from 9 (percentile, value) pairs.

    Percentiles in [0, 100] format. Values must be monotonically non-decreasing.
    Raises ValueError on invalid input.
    """
    if len(percentiles) != 9:
        raise ValueError(f"Expected 9 percentile points, got {len(percentiles)}")

    sorted_pts = sorted(percentiles, key=lambda pt: pt[0])

    for pct, _ in sorted_pts:
        if not (0.0 <= pct <= 100.0):
            raise ValueError(f"Percentile {pct} out of range [0, 100]")

    probs = tuple(pct / 100.0 for pct, _ in sorted_pts)
    vals = tuple(v for _, v in sorted_pts)

    for i in range(1, len(vals)):
        if vals[i] < vals[i - 1]:
            raise ValueError(
                f"Values must be monotonically non-decreasing: "
                f"{vals[i]} < {vals[i - 1]} at percentiles "
                f"{sorted_pts[i][0]} vs {sorted_pts[i - 1][0]}"
            )

    return PiecewiseCDF(probabilities=probs, values=vals)


def cdf_at(cdf: PiecewiseCDF, threshold: float) -> float:
    """Evaluate F(T) via linear interpolation. Returns 0.0 below min, 1.0 above max."""
    if not math.isfinite(threshold):
        raise ValueError(f"Threshold must be finite, got {threshold}")

    vals, probs = cdf.values, cdf.probabilities

    if threshold <= vals[0]:
        return 0.0
    if threshold >= vals[-1]:
        return 1.0

    for i in range(1, len(vals)):
        if threshold <= vals[i]:
            v_lo, v_hi = vals[i - 1], vals[i]
            p_lo, p_hi = probs[i - 1], probs[i]
            if v_hi == v_lo:
                # Flat segment: values are equal, return lower probability
                return p_lo
            fraction = (threshold - v_lo) / (v_hi - v_lo)
            return p_lo + fraction * (p_hi - p_lo)

    return 1.0  # pragma: no cover


def survival_at(cdf: PiecewiseCDF, threshold: float) -> float:
    """Return P(close > T) = 1 - F(T)."""
    return 1.0 - cdf_at(cdf, threshold)
