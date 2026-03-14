"""6 binary trade gates.

All six gates must pass before a trade is executed. Each gate is a pure
function that returns ``(passed, reason)`` — no I/O, no mutation.

Gates:
  1. Net edge — minimum edge threshold
  2. Signal agreement — consensus among signals
  3. Entropy — normalized binary entropy below ceiling
  4. VIX — market-volatility ceiling
  5. Event filter — minimum hours until next scheduled event
  6. Stress test — edge survives an adverse move
"""

from __future__ import annotations

import math


# ---------------------------------------------------------------------------
# Individual gates
# ---------------------------------------------------------------------------


def gate_net_edge(edge: float, min_edge: float = 0.05) -> tuple[bool, str]:
    """Pass if *edge* >= *min_edge*.

    Args:
        edge: Net edge of the trade.
        min_edge: Minimum acceptable edge (default 0.05).

    Returns:
        (passed, reason) tuple.
    """
    passed = edge >= min_edge
    reason = (
        f"edge {edge:.2f} >= min {min_edge:.2f}"
        if passed
        else f"edge {edge:.2f} < min {min_edge:.2f}"
    )
    return (passed, reason)


def gate_signal_agreement(
    signals_agree_pct: float, threshold: float = 0.50
) -> tuple[bool, str]:
    """Pass if *signals_agree_pct* >= *threshold*.

    Args:
        signals_agree_pct: Fraction of signals in agreement.
        threshold: Minimum agreement fraction (default 0.50).

    Returns:
        (passed, reason) tuple.
    """
    passed = signals_agree_pct >= threshold
    reason = (
        f"agreement {signals_agree_pct:.2f} >= threshold {threshold:.2f}"
        if passed
        else f"agreement {signals_agree_pct:.2f} < threshold {threshold:.2f}"
    )
    return (passed, reason)


def _normalized_binary_entropy(p: float) -> float:
    """Compute H(p) / H(0.5) where H is binary entropy.

    H(p) = -p * log2(p) - (1 - p) * log2(1 - p)
    H(0.5) = 1.0

    Boundary cases: H(0) = H(1) = 0.
    """
    if p <= 0.0 or p >= 1.0:
        return 0.0
    h = -(p * math.log2(p) + (1.0 - p) * math.log2(1.0 - p))
    return h  # H(0.5) = 1.0, so normalized = h / 1.0


def gate_entropy(
    p_combined: float, max_normalized_entropy: float = 0.95
) -> tuple[bool, str]:
    """Pass if normalized binary entropy is below *max_normalized_entropy*.

    Uses H(p) / H(0.5) where H is Shannon binary entropy.
    High entropy means the model is uncertain (close to a coin flip).

    Args:
        p_combined: Combined probability estimate.
        max_normalized_entropy: Ceiling for normalized entropy (default 0.95).

    Returns:
        (passed, reason) tuple.
    """
    norm_ent = _normalized_binary_entropy(p_combined)
    passed = norm_ent < max_normalized_entropy
    reason = (
        f"norm_entropy {norm_ent:.2f} < max {max_normalized_entropy:.2f}"
        if passed
        else f"norm_entropy {norm_ent:.2f} >= max {max_normalized_entropy:.2f}"
    )
    return (passed, reason)


def gate_vix(vix: float, max_vix: float = 40.0) -> tuple[bool, str]:
    """Pass if *vix* < *max_vix*.

    Args:
        vix: Current VIX value.
        max_vix: Maximum acceptable VIX (default 40.0).

    Returns:
        (passed, reason) tuple.
    """
    passed = vix < max_vix
    reason = (
        f"vix {vix:.1f} < max {max_vix:.1f}"
        if passed
        else f"vix {vix:.1f} >= max {max_vix:.1f}"
    )
    return (passed, reason)


def gate_event_filter(
    hours_to_event: float | None, min_hours: float = 2.0
) -> tuple[bool, str]:
    """Pass if there is no upcoming event or the event is far enough away.

    Args:
        hours_to_event: Hours until next scheduled event, or None if none.
        min_hours: Minimum hours required before an event (default 2.0).

    Returns:
        (passed, reason) tuple.
    """
    if hours_to_event is None:
        return (True, "no event scheduled")
    passed = hours_to_event >= min_hours
    reason = (
        f"hours_to_event {hours_to_event:.1f} >= min {min_hours:.1f}"
        if passed
        else f"hours_to_event {hours_to_event:.1f} < min {min_hours:.1f}"
    )
    return (passed, reason)


def gate_stress_test(
    edge: float, stress_delta: float = 0.05
) -> tuple[bool, str]:
    """Pass if edge survives an adverse move (edge - stress_delta > 0).

    Args:
        edge: Net edge of the trade.
        stress_delta: Adverse move magnitude (default 0.05).

    Returns:
        (passed, reason) tuple.
    """
    stressed_edge = edge - stress_delta
    passed = stressed_edge > 0
    reason = (
        f"stressed edge {stressed_edge:.4f} > 0"
        if passed
        else f"stressed edge {stressed_edge:.4f} <= 0"
    )
    return (passed, reason)


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------


def all_gates_pass(
    edge: float,
    signals_agree_pct: float,
    p_combined: float,
    vix: float,
    hours_to_event: float | None,
    *,
    min_edge: float = 0.05,
    signal_threshold: float = 0.50,
    max_normalized_entropy: float = 0.95,
    max_vix: float = 40.0,
    min_hours: float = 2.0,
    stress_delta: float = 0.05,
) -> tuple[bool, list[tuple[str, bool, str]]]:
    """Run all six trade gates and return aggregate result.

    ALL gates must pass for a trade to proceed.

    Args:
        edge: Net edge of the trade.
        signals_agree_pct: Fraction of signals in agreement.
        p_combined: Combined probability estimate.
        vix: Current VIX value.
        hours_to_event: Hours until next event, or None.
        min_edge: Minimum edge for gate_net_edge.
        signal_threshold: Threshold for gate_signal_agreement.
        max_normalized_entropy: Ceiling for gate_entropy.
        max_vix: Maximum VIX for gate_vix.
        min_hours: Minimum hours for gate_event_filter.
        stress_delta: Adverse move for gate_stress_test.

    Returns:
        (all_passed, results) where results is a list of
        (gate_name, passed, reason) tuples.
    """
    gates: list[tuple[str, tuple[bool, str]]] = [
        ("net_edge", gate_net_edge(edge, min_edge)),
        ("signal_agreement", gate_signal_agreement(signals_agree_pct, signal_threshold)),
        ("entropy", gate_entropy(p_combined, max_normalized_entropy)),
        ("vix", gate_vix(vix, max_vix)),
        ("event_filter", gate_event_filter(hours_to_event, min_hours)),
        ("stress_test", gate_stress_test(edge, stress_delta)),
    ]

    results = [(name, passed, reason) for name, (passed, reason) in gates]
    all_passed = all(passed for _, passed, _ in results)

    return (all_passed, results)
