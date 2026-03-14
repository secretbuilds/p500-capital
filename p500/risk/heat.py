"""Drawdown heat zone computation.

Computes a heat zone and sizing multiplier from drawdown percentage.
Five zones from GREEN (healthy) to BLACK (halted). Used by Kelly sizing
to scale down positions during drawdowns.
"""

from enum import Enum
from typing import Dict, Tuple

__all__ = [
    "HeatZone",
    "compute_drawdown",
    "compute_heat_zone",
    "heat_multiplier",
    "max_per_trade_pct",
]


class HeatZone(Enum):
    """Drawdown severity zones, from healthiest to most critical."""

    GREEN = "GREEN"
    YELLOW = "YELLOW"
    ORANGE = "ORANGE"
    RED = "RED"
    BLACK = "BLACK"


# Zone thresholds: (lower_bound_inclusive, zone)
# Ordered from highest threshold to lowest so first match wins.
_ZONE_THRESHOLDS: Tuple[Tuple[float, HeatZone], ...] = (
    (0.35, HeatZone.BLACK),
    (0.25, HeatZone.RED),
    (0.15, HeatZone.ORANGE),
    (0.10, HeatZone.YELLOW),
)

_MULTIPLIERS: Dict[HeatZone, float] = {
    HeatZone.GREEN: 1.0,
    HeatZone.YELLOW: 0.75,
    HeatZone.ORANGE: 0.50,
    HeatZone.RED: 0.25,
    HeatZone.BLACK: 0.0,
}

_MAX_PER_TRADE: Dict[HeatZone, float] = {
    HeatZone.GREEN: 0.05,
    HeatZone.YELLOW: 0.04,
    HeatZone.ORANGE: 0.03,
    HeatZone.RED: 0.01,
    HeatZone.BLACK: 0.0,
}


def compute_drawdown(current_equity: float, peak_equity: float) -> float:
    """Return drawdown as a fraction (0.0 = no drawdown, 0.35 = 35%).

    If current equity exceeds or equals peak, returns 0.0.
    If peak equity is zero, returns 0.0 to avoid division by zero.
    """
    if peak_equity <= 0:
        return 0.0
    if current_equity >= peak_equity:
        return 0.0
    return (peak_equity - current_equity) / peak_equity


def compute_heat_zone(drawdown_pct: float) -> HeatZone:
    """Map a drawdown fraction to its heat zone.

    Thresholds (inclusive lower bound):
        GREEN:  [0.00, 0.10)
        YELLOW: [0.10, 0.15)
        ORANGE: [0.15, 0.25)
        RED:    [0.25, 0.35)
        BLACK:  [0.35, ...)
    """
    for threshold, zone in _ZONE_THRESHOLDS:
        if drawdown_pct >= threshold:
            return zone
    return HeatZone.GREEN


def heat_multiplier(zone: HeatZone) -> float:
    """Return the position-sizing multiplier for a given heat zone.

    GREEN=1.0, YELLOW=0.75, ORANGE=0.50, RED=0.25, BLACK=0.0.
    """
    return _MULTIPLIERS[zone]


def max_per_trade_pct(zone: HeatZone) -> float:
    """Return the maximum per-trade equity percentage for a given heat zone.

    GREEN=5%, YELLOW=4%, ORANGE=3%, RED=1%, BLACK=0%.
    """
    return _MAX_PER_TRADE[zone]
