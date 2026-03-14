"""Synth Edge strategy: the primary trade-evaluation pipeline.

CDF -> ensemble -> Bayesian fusion -> FLB debias -> gates -> Kelly.

Pure function, deterministic, no I/O. Orchestrates all the math modules
built in Waves 1-2 into a single ``evaluate()`` entry point.
"""

from __future__ import annotations

from dataclasses import dataclass

from p500.capital.state import CapitalState
from p500.math.bayesian import bayesian_combine
from p500.math.cdf import build_cdf, survival_at
from p500.math.ensemble import ensemble_probability
from p500.math.flb import flb_debias
from p500.math.gates import all_gates_pass
from p500.math.kelly import conviction_tier, kelly_size
from p500.risk.heat import HeatZone, heat_multiplier
from p500.traders.config import TraderConfig


# ---------------------------------------------------------------------------
# TradeDecision frozen dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TradeDecision:
    """Immutable result of the Synth Edge evaluation pipeline."""

    should_trade: bool
    side: str  # "YES" or "NO"
    p_ensemble: float
    p_combined: float  # after Bayesian fusion
    p_debiased: float  # after FLB correction on market price
    edge: float  # p_combined - p_debiased
    kelly_fraction: float
    position_size: float  # USD
    tier: str  # "A", "B", or "C"
    gate_results: list  # from all_gates_pass
    breakdown: dict  # full audit trail


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _compute_signal_agreement(
    p_cdf: float,
    p_builtin: float,
    p_lp: float,
    p_debiased: float,
) -> float:
    """Fraction of the 3 signal sources that agree on direction vs debiased market.

    Each source "agrees" if it is on the same side of p_debiased as the
    ensemble majority.  Returns a value in {0.0, 1/3, 2/3, 1.0}.
    """
    directions = [
        1 if p_cdf > p_debiased else -1,
        1 if p_builtin > p_debiased else -1,
        1 if p_lp > p_debiased else -1,
    ]
    bullish_count = sum(1 for d in directions if d == 1)
    bearish_count = 3 - bullish_count
    return max(bullish_count, bearish_count) / 3.0


def _ensemble_weights_as_dict(config: TraderConfig) -> dict[str, float]:
    """Convert EnsembleWeights frozen dataclass to the dict expected by ensemble_probability."""
    ew = config.ensemble_weights
    return {
        "prediction_percentiles": ew.prediction_percentiles,
        "polymarket_up_down": ew.polymarket_up_down,
        "lp_probabilities": ew.lp_probabilities,
    }


def _no_trade_decision(
    *,
    side: str,
    p_ensemble: float,
    p_combined: float,
    p_debiased: float,
    edge: float,
    tier: str,
    gate_results: list,
    breakdown: dict,
) -> TradeDecision:
    """Build a TradeDecision with should_trade=False and zero sizing."""
    return TradeDecision(
        should_trade=False,
        side=side,
        p_ensemble=p_ensemble,
        p_combined=p_combined,
        p_debiased=p_debiased,
        edge=edge,
        kelly_fraction=0.0,
        position_size=0.0,
        tier=tier,
        gate_results=gate_results,
        breakdown=breakdown,
    )


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def evaluate(
    config: TraderConfig,
    synth_data: dict,  # {percentiles, lp_probs, up_down}
    market_price: float,  # current Polymarket price (0-1)
    vix: float,
    event_shrinkage: float,  # 1.0 for hackathon (cut)
    uw_signal: str,  # "neutral" if no UW data
    existing_positions: dict,  # {ticker: deployed_amount}
    capital_state: CapitalState,
    heat_zone: HeatZone,
    n_historical_trades: int,
    premarket_gap_pct: float | None = None,
) -> TradeDecision:
    """Run the full Synth Edge evaluation pipeline.

    Pipeline steps:
    1. Build PiecewiseCDF from synth_data["percentiles"]
    2. Compute p_cdf = survival_at(cdf, market_price) or use up_down
    3. Get p_builtin from synth_data["up_down"]
    4. Get p_lp from synth_data["lp_probs"]
    5. Ensemble: weighted combination of the three
    6. Bayesian: fuse with VIX, event shrinkage, UW signal
    7. FLB debias: correct market price for favorite-longshot bias
    8. Compute edge = p_combined - p_debiased
    9. Determine side: YES if edge > 0, NO if edge < 0
    10. Run all 6 gates
    11. If any gate fails: return no-trade decision
    12. Kelly: compute position size
    13. Return full TradeDecision

    Pure function -- never mutates any input, fully deterministic.
    """
    # --- Step 1: Build CDF from percentiles ---
    cdf = build_cdf(synth_data["percentiles"])

    # --- Step 2: Compute p_cdf based on contract type ---
    if config.contract_type == "closes_above":
        p_cdf = survival_at(cdf, market_price)
    else:
        # For "up_down" contracts, use the up_down probability directly
        p_cdf = float(synth_data["up_down"])

    # --- Step 3 & 4: Extract other signal probabilities ---
    p_builtin = float(synth_data["up_down"])
    p_lp = float(synth_data["lp_probs"])

    # --- Step 5: Ensemble ---
    weights = _ensemble_weights_as_dict(config)
    p_ensemble = ensemble_probability(p_cdf, p_builtin, p_lp, weights)

    # --- Step 6: Bayesian fusion ---
    p_combined = bayesian_combine(
        p_ensemble, vix, event_shrinkage, uw_signal, premarket_gap_pct
    )

    # --- Step 7: FLB debias market price ---
    p_debiased = flb_debias(market_price, config.flb_alpha)

    # --- Step 8: Compute edge ---
    edge = p_combined - p_debiased

    # --- Step 9: Determine side ---
    side = "YES" if edge >= 0 else "NO"
    abs_edge = abs(edge)

    # --- Signal agreement for gates and Kelly ---
    signal_agree_pct = _compute_signal_agreement(p_cdf, p_builtin, p_lp, p_debiased)

    # --- Build partial breakdown (populated before gates) ---
    breakdown: dict = {
        "p_cdf": p_cdf,
        "p_builtin": p_builtin,
        "p_lp": p_lp,
        "p_ensemble": p_ensemble,
        "p_combined": p_combined,
        "p_debiased": p_debiased,
        "edge": edge,
        "abs_edge": abs_edge,
        "side": side,
        "signal_agree_pct": signal_agree_pct,
        "gates_passed": False,
        "gate_details": [],
        "kelly_audit": {},
    }

    # --- Step 10: Run all 6 gates ---
    gt = config.gate_thresholds
    gates_passed, gate_details = all_gates_pass(
        edge=abs_edge,
        signals_agree_pct=signal_agree_pct,
        p_combined=p_combined,
        vix=vix,
        hours_to_event=None,  # event filter not wired yet
        min_edge=gt.min_edge,
        signal_threshold=gt.min_signal_agreement,
        max_normalized_entropy=gt.max_entropy,
        max_vix=gt.max_vix,
        min_hours=gt.min_hours_to_event,
        stress_delta=gt.stress_delta,
    )

    # Finalize breakdown gate fields
    breakdown = {**breakdown, "gates_passed": gates_passed, "gate_details": gate_details}

    # --- Conviction tier for Kelly ---
    tier_label, _tier_mult = conviction_tier(signal_agree_pct)

    # --- Step 11: If any gate fails, return no-trade ---
    if not gates_passed:
        return _no_trade_decision(
            side=side,
            p_ensemble=p_ensemble,
            p_combined=p_combined,
            p_debiased=p_debiased,
            edge=edge,
            tier=tier_label,
            gate_results=gate_details,
            breakdown=breakdown,
        )

    # --- Step 12: Kelly sizing ---
    h_mult = heat_multiplier(heat_zone)
    position_size, kelly_audit = kelly_size(
        p_combined=p_combined,
        p_debiased=p_debiased,
        bankroll=capital_state.total_equity,
        n_trades=n_historical_trades,
        signals_agree_pct=signal_agree_pct,
        kelly_base=config.kelly_base,
        heat_multiplier=h_mult,
    )

    raw_fraction = kelly_audit.get("final_fraction", 0.0)
    kelly_fraction = float(raw_fraction)  # type: ignore[arg-type]

    # Finalize breakdown with kelly audit
    breakdown = {**breakdown, "kelly_audit": kelly_audit}

    # --- Step 13: Return full TradeDecision ---
    return TradeDecision(
        should_trade=True,
        side=side,
        p_ensemble=p_ensemble,
        p_combined=p_combined,
        p_debiased=p_debiased,
        edge=edge,
        kelly_fraction=kelly_fraction,
        position_size=position_size,
        tier=tier_label,
        gate_results=gate_details,
        breakdown=breakdown,
    )
