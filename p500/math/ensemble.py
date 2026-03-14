"""3-endpoint ensemble probability combiner.

Combines probabilities from three Synth endpoints into a single
weighted ensemble estimate.  Pure function, no I/O.
"""

from __future__ import annotations

_WEIGHT_SUM_TOLERANCE = 0.001
_CLAMP_LOW = 0.001
_CLAMP_HIGH = 0.999

_REQUIRED_WEIGHT_KEYS = frozenset({
    "prediction_percentiles",
    "polymarket_up_down",
    "lp_probabilities",
})

DEFAULT_WEIGHTS: dict[str, float] = {
    "prediction_percentiles": 0.50,
    "polymarket_up_down": 0.30,
    "lp_probabilities": 0.20,
}


def _validate_probability(value: float, name: str) -> None:
    """Raise ValueError if *value* is not in [0, 1]."""
    if value < 0.0 or value > 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {value}")


def _validate_weights(weights: dict[str, float]) -> None:
    """Raise ValueError if weight keys or sum are invalid."""
    if set(weights.keys()) != _REQUIRED_WEIGHT_KEYS:
        raise ValueError(
            f"weights keys must be {sorted(_REQUIRED_WEIGHT_KEYS)}, "
            f"got {sorted(weights.keys())}"
        )
    weight_sum = sum(weights.values())
    if abs(weight_sum - 1.0) > _WEIGHT_SUM_TOLERANCE:
        raise ValueError(
            f"weights must sum to 1.0 (tolerance {_WEIGHT_SUM_TOLERANCE}), "
            f"got {weight_sum}"
        )


def ensemble_probability(
    p_cdf: float,
    p_builtin: float,
    p_lp: float,
    weights: dict[str, float] | None = None,
) -> float:
    """Combine three endpoint probabilities into a weighted ensemble estimate.

    Args:
        p_cdf: Probability from the CDF / prediction-percentiles endpoint.
               Must be in [0, 1].
        p_builtin: Probability from the Polymarket up/down endpoint.
                   Must be in [0, 1].
        p_lp: Probability from the LP-probabilities endpoint.
              Must be in [0, 1].
        weights: Optional mapping of endpoint name to weight.  Must contain
                 exactly the keys ``prediction_percentiles``,
                 ``polymarket_up_down``, and ``lp_probabilities``, and the
                 values must sum to 1.0 (tolerance 0.001).
                 Defaults to ``DEFAULT_WEIGHTS``.

    Returns:
        Weighted average probability clamped to (0.001, 0.999).

    Raises:
        ValueError: If any input probability is outside [0, 1], weight keys
                    are wrong, or weights do not sum to 1.0.
    """
    _validate_probability(p_cdf, "p_cdf")
    _validate_probability(p_builtin, "p_builtin")
    _validate_probability(p_lp, "p_lp")

    effective_weights = weights if weights is not None else DEFAULT_WEIGHTS
    _validate_weights(effective_weights)

    raw = (
        effective_weights["prediction_percentiles"] * p_cdf
        + effective_weights["polymarket_up_down"] * p_builtin
        + effective_weights["lp_probabilities"] * p_lp
    )

    return max(_CLAMP_LOW, min(_CLAMP_HIGH, raw))
