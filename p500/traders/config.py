"""TraderConfig frozen dataclass with validation and serialization.

Fully specifies a trader's behavior. Immutable -- changes produce new
objects via ``with_changes()``.  The Director creates these when spawning
traders.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

_ENSEMBLE_WEIGHT_TOLERANCE = 0.001


# ---------------------------------------------------------------------------
# Supporting frozen dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EnsembleWeights:
    """Relative weights for each signal source in the ensemble."""

    prediction_percentiles: float = 0.50
    polymarket_up_down: float = 0.30
    lp_probabilities: float = 0.20


@dataclass(frozen=True)
class GateThresholds:
    """Gate thresholds that must be satisfied before a trade is placed."""

    min_edge: float = 0.05
    min_signal_agreement: float = 0.50
    max_entropy: float = 0.95
    max_vix: float = 40.0
    min_hours_to_event: float = 2.0
    stress_delta: float = 0.05


# ---------------------------------------------------------------------------
# Main config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TraderConfig:
    """Immutable configuration for a single trader instance.

    Required fields:
        trader_id, strategy_name, ticker, contract_type

    All other fields carry sensible defaults.  Use ``with_changes()`` to
    derive a new config with specific overrides.
    """

    trader_id: str
    strategy_name: str
    ticker: str
    contract_type: str  # "up_down" | "closes_above"

    kelly_base: float = 0.25
    flb_alpha: float = 1.10
    min_edge: float = 0.05
    ensemble_weights: EnsembleWeights = field(default_factory=EnsembleWeights)
    gate_thresholds: GateThresholds = field(default_factory=GateThresholds)
    entry_window_start: str = "09:30"
    entry_window_end: str = "15:30"
    max_position_pct: float = 0.05
    paper_trading: bool = True
    paused: bool = False


# ---------------------------------------------------------------------------
# Pure helper functions
# ---------------------------------------------------------------------------


def with_changes(config: TraderConfig, **changes: object) -> TraderConfig:
    """Return a *new* ``TraderConfig`` with the specified fields replaced."""
    return dataclasses.replace(config, **changes)  # type: ignore[arg-type]


def validate_config(config: TraderConfig) -> None:
    """Raise ``ValueError`` if *config* contains invalid values."""

    if config.min_edge < 0.02:
        msg = f"min_edge must be >= 0.02, got {config.min_edge}"
        raise ValueError(msg)

    if not 0.10 <= config.kelly_base <= 0.50:
        msg = f"kelly_base must be in [0.10, 0.50], got {config.kelly_base}"
        raise ValueError(msg)

    if not 1.0 <= config.flb_alpha <= 1.30:
        msg = f"flb_alpha must be in [1.0, 1.30], got {config.flb_alpha}"
        raise ValueError(msg)

    if not 0.0 < config.max_position_pct <= 0.15:
        msg = f"max_position_pct must be in (0, 0.15], got {config.max_position_pct}"
        raise ValueError(msg)

    weights = config.ensemble_weights
    weight_sum = (
        weights.prediction_percentiles
        + weights.polymarket_up_down
        + weights.lp_probabilities
    )
    if abs(weight_sum - 1.0) > _ENSEMBLE_WEIGHT_TOLERANCE:
        msg = (
            f"ensemble weights must sum to ~1.0 (tolerance {_ENSEMBLE_WEIGHT_TOLERANCE}), "
            f"got {weight_sum}"
        )
        raise ValueError(msg)


def to_dict(config: TraderConfig) -> dict:
    """Serialize *config* to a plain ``dict`` (nested dataclasses become dicts)."""
    return dataclasses.asdict(config)


def from_dict(data: dict) -> TraderConfig:
    """Deserialize a plain ``dict`` into a ``TraderConfig``."""
    # Pull out nested dicts and reconstruct frozen dataclasses
    raw = dict(data)  # shallow copy -- do not mutate caller's dict

    ensemble_data = raw.pop("ensemble_weights", None)
    gate_data = raw.pop("gate_thresholds", None)

    ensemble_weights = (
        EnsembleWeights(**ensemble_data)
        if isinstance(ensemble_data, dict)
        else EnsembleWeights()
    )
    gate_thresholds = (
        GateThresholds(**gate_data)
        if isinstance(gate_data, dict)
        else GateThresholds()
    )

    return TraderConfig(
        ensemble_weights=ensemble_weights,
        gate_thresholds=gate_thresholds,
        **raw,
    )
