"""Tests for TraderConfig frozen dataclass with validation."""

from dataclasses import FrozenInstanceError

import pytest

from p500.traders.config import (
    EnsembleWeights,
    GateThresholds,
    TraderConfig,
    from_dict,
    to_dict,
    validate_config,
    with_changes,
)


def _make_config(**overrides: object) -> TraderConfig:
    """Create a valid TraderConfig with optional overrides."""
    defaults: dict = {
        "trader_id": "t-001",
        "strategy_name": "momentum",
        "ticker": "AAPL",
        "contract_type": "up_down",
    }
    defaults.update(overrides)
    return TraderConfig(**defaults)


# -- Default config is valid ---------------------------------------------------


class TestDefaultConfig:
    """A config created with only required fields should pass validation."""

    def test_default_config_is_valid(self) -> None:
        cfg = _make_config()
        validate_config(cfg)  # should not raise

    def test_required_fields_present(self) -> None:
        cfg = _make_config()
        assert cfg.trader_id == "t-001"
        assert cfg.strategy_name == "momentum"
        assert cfg.ticker == "AAPL"
        assert cfg.contract_type == "up_down"

    def test_default_values(self) -> None:
        cfg = _make_config()
        assert cfg.kelly_base == 0.25
        assert cfg.flb_alpha == 1.10
        assert cfg.min_edge == 0.05
        assert cfg.entry_window_start == "09:30"
        assert cfg.entry_window_end == "15:30"
        assert cfg.max_position_pct == 0.05
        assert cfg.paper_trading is True
        assert cfg.paused is False

    def test_default_ensemble_weights(self) -> None:
        cfg = _make_config()
        assert cfg.ensemble_weights.prediction_percentiles == 0.50
        assert cfg.ensemble_weights.polymarket_up_down == 0.30
        assert cfg.ensemble_weights.lp_probabilities == 0.20

    def test_default_gate_thresholds(self) -> None:
        cfg = _make_config()
        assert cfg.gate_thresholds.min_edge == 0.05
        assert cfg.gate_thresholds.min_signal_agreement == 0.50
        assert cfg.gate_thresholds.max_entropy == 0.95
        assert cfg.gate_thresholds.max_vix == 40.0
        assert cfg.gate_thresholds.min_hours_to_event == 2.0
        assert cfg.gate_thresholds.stress_delta == 0.05


# -- Immutability --------------------------------------------------------------


class TestImmutability:
    """Frozen dataclasses reject attribute assignment."""

    def test_cannot_set_trader_id(self) -> None:
        cfg = _make_config()
        with pytest.raises(FrozenInstanceError):
            cfg.trader_id = "other"  # type: ignore[misc]

    def test_cannot_set_kelly_base(self) -> None:
        cfg = _make_config()
        with pytest.raises(FrozenInstanceError):
            cfg.kelly_base = 0.50  # type: ignore[misc]

    def test_ensemble_weights_frozen(self) -> None:
        weights = EnsembleWeights()
        with pytest.raises(FrozenInstanceError):
            weights.prediction_percentiles = 0.99  # type: ignore[misc]

    def test_gate_thresholds_frozen(self) -> None:
        gates = GateThresholds()
        with pytest.raises(FrozenInstanceError):
            gates.min_edge = 0.99  # type: ignore[misc]


# -- with_changes --------------------------------------------------------------


class TestWithChanges:
    """with_changes returns a new config; original is unchanged."""

    def test_returns_new_object(self) -> None:
        original = _make_config()
        updated = with_changes(original, kelly_base=0.30)
        assert updated is not original
        assert updated.kelly_base == 0.30

    def test_original_unchanged(self) -> None:
        original = _make_config()
        with_changes(original, kelly_base=0.30)
        assert original.kelly_base == 0.25

    def test_multiple_changes(self) -> None:
        original = _make_config()
        updated = with_changes(original, kelly_base=0.30, paused=True, ticker="MSFT")
        assert updated.kelly_base == 0.30
        assert updated.paused is True
        assert updated.ticker == "MSFT"
        # untouched fields
        assert updated.trader_id == original.trader_id
        assert updated.strategy_name == original.strategy_name

    def test_no_changes_returns_equal_copy(self) -> None:
        original = _make_config()
        updated = with_changes(original)
        assert updated == original
        assert updated is not original


# -- Validation ----------------------------------------------------------------


class TestValidation:
    """validate_config raises ValueError for invalid configs."""

    def test_invalid_min_edge_too_low(self) -> None:
        cfg = _make_config(min_edge=0.01)
        with pytest.raises(ValueError, match="min_edge"):
            validate_config(cfg)

    def test_min_edge_boundary_valid(self) -> None:
        cfg = _make_config(min_edge=0.02)
        validate_config(cfg)  # should not raise

    def test_invalid_kelly_base_too_low(self) -> None:
        cfg = _make_config(kelly_base=0.05)
        with pytest.raises(ValueError, match="kelly_base"):
            validate_config(cfg)

    def test_invalid_kelly_base_too_high(self) -> None:
        cfg = _make_config(kelly_base=0.60)
        with pytest.raises(ValueError, match="kelly_base"):
            validate_config(cfg)

    def test_kelly_base_boundary_valid(self) -> None:
        cfg = _make_config(kelly_base=0.10)
        validate_config(cfg)
        cfg = _make_config(kelly_base=0.50)
        validate_config(cfg)

    def test_invalid_flb_alpha_too_low(self) -> None:
        cfg = _make_config(flb_alpha=0.99)
        with pytest.raises(ValueError, match="flb_alpha"):
            validate_config(cfg)

    def test_invalid_flb_alpha_too_high(self) -> None:
        cfg = _make_config(flb_alpha=1.31)
        with pytest.raises(ValueError, match="flb_alpha"):
            validate_config(cfg)

    def test_flb_alpha_boundary_valid(self) -> None:
        cfg = _make_config(flb_alpha=1.0)
        validate_config(cfg)
        cfg = _make_config(flb_alpha=1.30)
        validate_config(cfg)

    def test_invalid_max_position_pct_zero(self) -> None:
        cfg = _make_config(max_position_pct=0.0)
        with pytest.raises(ValueError, match="max_position_pct"):
            validate_config(cfg)

    def test_invalid_max_position_pct_negative(self) -> None:
        cfg = _make_config(max_position_pct=-0.01)
        with pytest.raises(ValueError, match="max_position_pct"):
            validate_config(cfg)

    def test_invalid_max_position_pct_too_high(self) -> None:
        cfg = _make_config(max_position_pct=0.16)
        with pytest.raises(ValueError, match="max_position_pct"):
            validate_config(cfg)

    def test_max_position_pct_boundary_valid(self) -> None:
        cfg = _make_config(max_position_pct=0.15)
        validate_config(cfg)
        cfg = _make_config(max_position_pct=0.01)
        validate_config(cfg)

    def test_bad_ensemble_weights_sum(self) -> None:
        bad_weights = EnsembleWeights(
            prediction_percentiles=0.50,
            polymarket_up_down=0.30,
            lp_probabilities=0.30,
        )
        cfg = _make_config(ensemble_weights=bad_weights)
        with pytest.raises(ValueError, match="ensemble weights"):
            validate_config(cfg)

    def test_ensemble_weights_within_tolerance(self) -> None:
        # Weights sum to 1.0005 — within 0.001 tolerance
        weights = EnsembleWeights(
            prediction_percentiles=0.5005,
            polymarket_up_down=0.30,
            lp_probabilities=0.20,
        )
        cfg = _make_config(ensemble_weights=weights)
        validate_config(cfg)  # should not raise


# -- Serialization round-trip ---------------------------------------------------


class TestSerialization:
    """to_dict and from_dict preserve all fields."""

    def test_round_trip_default(self) -> None:
        original = _make_config()
        data = to_dict(original)
        restored = from_dict(data)
        assert restored == original

    def test_round_trip_custom_values(self) -> None:
        weights = EnsembleWeights(
            prediction_percentiles=0.40,
            polymarket_up_down=0.35,
            lp_probabilities=0.25,
        )
        gates = GateThresholds(
            min_edge=0.03,
            min_signal_agreement=0.60,
            max_entropy=0.90,
            max_vix=35.0,
            min_hours_to_event=3.0,
            stress_delta=0.08,
        )
        original = _make_config(
            kelly_base=0.30,
            flb_alpha=1.20,
            min_edge=0.04,
            ensemble_weights=weights,
            gate_thresholds=gates,
            entry_window_start="10:00",
            entry_window_end="14:00",
            max_position_pct=0.10,
            paper_trading=False,
            paused=True,
        )
        data = to_dict(original)
        restored = from_dict(data)
        assert restored == original

    def test_to_dict_returns_plain_dict(self) -> None:
        cfg = _make_config()
        data = to_dict(cfg)
        assert isinstance(data, dict)
        assert isinstance(data["ensemble_weights"], dict)
        assert isinstance(data["gate_thresholds"], dict)

    def test_to_dict_contains_all_fields(self) -> None:
        cfg = _make_config()
        data = to_dict(cfg)
        expected_keys = {
            "trader_id",
            "strategy_name",
            "ticker",
            "contract_type",
            "kelly_base",
            "flb_alpha",
            "min_edge",
            "ensemble_weights",
            "gate_thresholds",
            "entry_window_start",
            "entry_window_end",
            "max_position_pct",
            "paper_trading",
            "paused",
        }
        assert set(data.keys()) == expected_keys
