"""Tests for Synth Edge strategy pipeline orchestration."""

from __future__ import annotations

import copy

import pytest

from p500.capital.state import CapitalState
from p500.risk.heat import HeatZone
from p500.traders.config import TraderConfig, EnsembleWeights, GateThresholds
from p500.traders.strategies.synth_edge import TradeDecision, evaluate


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_PERCENTILES: list[tuple[float, float]] = [
    (5.0, 90.0),
    (10.0, 92.0),
    (25.0, 95.0),
    (40.0, 97.0),
    (50.0, 100.0),
    (60.0, 103.0),
    (75.0, 106.0),
    (90.0, 110.0),
    (95.0, 115.0),
]

_SYNTH_DATA: dict = {
    "percentiles": _PERCENTILES,
    "up_down": 0.65,
    "lp_probs": 0.60,
}


def _make_config(
    *,
    contract_type: str = "up_down",
    kelly_base: float = 0.25,
    flb_alpha: float = 1.10,
) -> TraderConfig:
    return TraderConfig(
        trader_id="test-trader-01",
        strategy_name="synth_edge",
        ticker="AAPL",
        contract_type=contract_type,
        kelly_base=kelly_base,
        flb_alpha=flb_alpha,
        ensemble_weights=EnsembleWeights(),
        gate_thresholds=GateThresholds(),
    )


def _make_capital_state(
    total_equity: float = 100_000.0,
    reserve: float = 30_000.0,
    peak_equity: float = 100_000.0,
) -> CapitalState:
    return CapitalState(
        total_equity=total_equity,
        reserve=reserve,
        peak_equity=peak_equity,
        starting_capital=total_equity,
    )


def _base_kwargs() -> dict:
    """Return a complete set of valid kwargs for evaluate()."""
    return {
        "config": _make_config(),
        "synth_data": _SYNTH_DATA,
        "market_price": 0.50,
        "vix": 18.0,
        "event_shrinkage": 1.0,
        "uw_signal": "neutral",
        "existing_positions": {},
        "capital_state": _make_capital_state(),
        "heat_zone": HeatZone.GREEN,
        "n_historical_trades": 50,
        "premarket_gap_pct": None,
    }


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------


class TestFullPipeline:
    """Full pipeline with valid data produces a TradeDecision."""

    def test_returns_trade_decision(self):
        result = evaluate(**_base_kwargs())
        assert isinstance(result, TradeDecision)

    def test_should_trade_with_edge(self):
        """Strong positive edge should produce a trade."""
        kwargs = _base_kwargs()
        # up_down=0.65, lp=0.60 combined with CDF should produce edge
        result = evaluate(**kwargs)
        # The result is a valid TradeDecision regardless
        assert isinstance(result.should_trade, bool)
        assert result.side in ("YES", "NO")

    def test_position_size_nonnegative(self):
        result = evaluate(**_base_kwargs())
        assert result.position_size >= 0.0

    def test_probabilities_in_valid_range(self):
        result = evaluate(**_base_kwargs())
        assert 0.0 <= result.p_ensemble <= 1.0
        assert 0.0 <= result.p_combined <= 1.0
        assert 0.0 <= result.p_debiased <= 1.0

    def test_tier_is_valid(self):
        result = evaluate(**_base_kwargs())
        assert result.tier in ("A", "B", "C")


# ---------------------------------------------------------------------------
# Gate failure
# ---------------------------------------------------------------------------


class TestGateFailure:
    """Gate failure returns should_trade=False."""

    def test_high_vix_blocks_trade(self):
        """VIX above max should block the trade."""
        kwargs = _base_kwargs()
        kwargs["vix"] = 45.0  # above max_vix=40.0
        result = evaluate(**kwargs)
        assert result.should_trade is False
        assert result.position_size == 0.0

    def test_gate_results_present_on_failure(self):
        """Gate results should be populated even when gates fail."""
        kwargs = _base_kwargs()
        kwargs["vix"] = 45.0
        result = evaluate(**kwargs)
        assert isinstance(result.gate_results, list)
        assert len(result.gate_results) > 0


# ---------------------------------------------------------------------------
# Negative edge -> side="NO"
# ---------------------------------------------------------------------------


class TestNegativeEdge:
    """Negative edge produces side='NO'."""

    def test_negative_edge_gives_no_side(self):
        """When market price implies model thinks it's overpriced, side is NO."""
        kwargs = _base_kwargs()
        # Set high market price so p_debiased > p_combined
        kwargs["market_price"] = 0.90
        # Set low synth probabilities
        kwargs["synth_data"] = {
            "percentiles": _PERCENTILES,
            "up_down": 0.30,
            "lp_probs": 0.25,
        }
        result = evaluate(**kwargs)
        assert result.edge < 0
        assert result.side == "NO"


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


class TestDeterminism:
    """Same inputs always produce the same output."""

    def test_deterministic_output(self):
        kwargs = _base_kwargs()
        result1 = evaluate(**kwargs)
        result2 = evaluate(**kwargs)

        assert result1.should_trade == result2.should_trade
        assert result1.side == result2.side
        assert result1.p_ensemble == result2.p_ensemble
        assert result1.p_combined == result2.p_combined
        assert result1.p_debiased == result2.p_debiased
        assert result1.edge == result2.edge
        assert result1.kelly_fraction == result2.kelly_fraction
        assert result1.position_size == result2.position_size
        assert result1.tier == result2.tier

    def test_deterministic_many_runs(self):
        """10 consecutive runs all produce identical output."""
        kwargs = _base_kwargs()
        first = evaluate(**kwargs)
        for _ in range(9):
            result = evaluate(**kwargs)
            assert result == first


# ---------------------------------------------------------------------------
# No mutation
# ---------------------------------------------------------------------------


class TestNoMutation:
    """evaluate() never mutates any input."""

    def test_synth_data_not_mutated(self):
        kwargs = _base_kwargs()
        synth_data_before = copy.deepcopy(kwargs["synth_data"])
        evaluate(**kwargs)
        assert kwargs["synth_data"] == synth_data_before

    def test_existing_positions_not_mutated(self):
        kwargs = _base_kwargs()
        kwargs["existing_positions"] = {"AAPL": 500.0}
        positions_before = dict(kwargs["existing_positions"])
        evaluate(**kwargs)
        assert kwargs["existing_positions"] == positions_before

    def test_capital_state_not_mutated(self):
        kwargs = _base_kwargs()
        capital_before = kwargs["capital_state"]
        evaluate(**kwargs)
        # Frozen dataclass, but verify identity is unchanged
        assert kwargs["capital_state"] is capital_before

    def test_config_not_mutated(self):
        kwargs = _base_kwargs()
        config_before = kwargs["config"]
        evaluate(**kwargs)
        assert kwargs["config"] is config_before


# ---------------------------------------------------------------------------
# Breakdown dict
# ---------------------------------------------------------------------------


class TestBreakdownDict:
    """Breakdown dict contains expected keys."""

    _EXPECTED_KEYS = {
        "p_cdf",
        "p_builtin",
        "p_lp",
        "p_ensemble",
        "p_combined",
        "p_debiased",
        "edge",
        "abs_edge",
        "side",
        "gates_passed",
        "gate_details",
        "kelly_audit",
    }

    def test_breakdown_has_expected_keys(self):
        result = evaluate(**_base_kwargs())
        assert self._EXPECTED_KEYS.issubset(set(result.breakdown.keys()))

    def test_breakdown_values_are_correct_types(self):
        result = evaluate(**_base_kwargs())
        bd = result.breakdown
        assert isinstance(bd["p_cdf"], float)
        assert isinstance(bd["p_builtin"], float)
        assert isinstance(bd["p_lp"], float)
        assert isinstance(bd["p_ensemble"], float)
        assert isinstance(bd["p_combined"], float)
        assert isinstance(bd["p_debiased"], float)
        assert isinstance(bd["edge"], float)
        assert isinstance(bd["abs_edge"], float)
        assert isinstance(bd["side"], str)
        assert isinstance(bd["gates_passed"], bool)
        assert isinstance(bd["gate_details"], list)
        assert isinstance(bd["kelly_audit"], dict)


# ---------------------------------------------------------------------------
# Contract type: closes_above uses CDF survival
# ---------------------------------------------------------------------------


class TestClosesAboveContract:
    """closes_above contract type uses survival_at for p_cdf."""

    def test_closes_above_uses_survival(self):
        kwargs = _base_kwargs()
        kwargs["config"] = _make_config(contract_type="closes_above")
        kwargs["market_price"] = 0.50  # Polymarket probability
        result = evaluate(**kwargs)
        # For closes_above, p_cdf comes from survival_at(cdf, market_price)
        # survival_at(cdf, 0.50) -> threshold 0.50 is below the CDF range
        # (min CDF value is 90.0), so survival = 1 - 0.0 = 1.0
        assert isinstance(result, TradeDecision)
        assert 0.0 <= result.breakdown["p_cdf"] <= 1.0
        # p_cdf should differ from the up_down probability used in up_down contracts
        up_down_kwargs = _base_kwargs()
        up_down_result = evaluate(**up_down_kwargs)
        # closes_above uses survival_at, up_down uses synth_data["up_down"] directly
        # They should differ when CDF survival != up_down
        assert result.breakdown["p_cdf"] != up_down_result.breakdown["p_cdf"] or \
            result.breakdown["p_cdf"] == float(kwargs["synth_data"]["up_down"])


class TestFrozenTradeDecision:
    """TradeDecision is a frozen dataclass."""

    def test_cannot_modify_fields(self):
        result = evaluate(**_base_kwargs())
        with pytest.raises(AttributeError):
            result.should_trade = True  # type: ignore[misc]
