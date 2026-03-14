"""Tests for p500.main — entry point and orchestrator."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from p500.capital.state import CapitalState
from p500.main import (
    NullWSClient,
    SecretRedactionFilter,
    StateHolder,
    _configure_logging,
    _load_or_create_capital,
    _validate_config,
)
from p500.risk.circuit_breakers import CircuitBreakerState
from p500.risk.heat import HeatZone


# ---------------------------------------------------------------------------
# StateHolder tests
# ---------------------------------------------------------------------------


class TestStateHolder:
    """Test the generic mutable wrapper for immutable values."""

    def test_get_returns_initial_value(self) -> None:
        holder: StateHolder[int] = StateHolder(42)
        assert holder.get() == 42

    def test_set_replaces_value(self) -> None:
        holder: StateHolder[str] = StateHolder("initial")
        holder.set("updated")
        assert holder.get() == "updated"

    def test_set_preserves_immutability_of_held_object(self) -> None:
        """Setting a new value doesn't mutate the old one."""
        state_a = CapitalState(
            total_equity=10000.0,
            reserve=10000.0,
            peak_equity=10000.0,
            starting_capital=10000.0,
        )
        state_b = CapitalState(
            total_equity=9500.0,
            reserve=9500.0,
            peak_equity=10000.0,
            starting_capital=10000.0,
        )
        holder: StateHolder[CapitalState] = StateHolder(state_a)
        holder.set(state_b)

        # Original state_a is unchanged
        assert state_a.total_equity == 10000.0
        assert holder.get().total_equity == 9500.0

    def test_get_set_with_heat_zone(self) -> None:
        holder: StateHolder[HeatZone] = StateHolder(HeatZone.GREEN)
        assert holder.get() == HeatZone.GREEN
        holder.set(HeatZone.RED)
        assert holder.get() == HeatZone.RED

    def test_get_set_with_circuit_breaker_state(self) -> None:
        initial = CircuitBreakerState()
        holder: StateHolder[CircuitBreakerState] = StateHolder(initial)
        assert holder.get().daily_loss_pct == 0.0

        updated = CircuitBreakerState(daily_loss_pct=5.0)
        holder.set(updated)
        assert holder.get().daily_loss_pct == 5.0
        # Original unchanged
        assert initial.daily_loss_pct == 0.0


# ---------------------------------------------------------------------------
# NullWSClient tests
# ---------------------------------------------------------------------------


class TestNullWSClient:
    """Test the no-op WebSocket client."""

    def test_is_connected_returns_false(self) -> None:
        client = NullWSClient()
        assert client.is_connected() is False

    def test_last_update_time_is_none(self) -> None:
        client = NullWSClient()
        assert client.last_update_time is None

    @pytest.mark.asyncio
    async def test_disconnect_is_noop(self) -> None:
        client = NullWSClient()
        await client.disconnect()  # should not raise

    @pytest.mark.asyncio
    async def test_connect_blocks(self) -> None:
        """Connect should block indefinitely (we cancel after a short wait)."""
        client = NullWSClient()
        task = asyncio.create_task(client.connect())
        await asyncio.sleep(0.05)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


# ---------------------------------------------------------------------------
# SecretRedactionFilter tests
# ---------------------------------------------------------------------------


class TestSecretRedactionFilter:
    """Test that API keys and secrets are redacted from log output."""

    def test_redacts_api_key_in_message(self) -> None:
        filt = SecretRedactionFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Connecting with api_key=sk_live_abc123xyz789def",
            args=(),
            exc_info=None,
        )
        filt.filter(record)
        assert "sk_live_abc123xyz789def" not in record.msg
        assert "***REDACTED***" in record.msg

    def test_redacts_token(self) -> None:
        filt = SecretRedactionFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Authorization: Bearer eyJhbGciOiJIUzI1NiJ9abcdef",
            args=(),
            exc_info=None,
        )
        filt.filter(record)
        assert "eyJhbGciOiJIUzI1NiJ9abcdef" not in record.msg
        assert "***REDACTED***" in record.msg

    def test_preserves_non_secret_messages(self) -> None:
        filt = SecretRedactionFilter()
        original = "Connected to database at /data/p500.db"
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg=original,
            args=(),
            exc_info=None,
        )
        filt.filter(record)
        assert record.msg == original

    def test_filter_always_returns_true(self) -> None:
        filt = SecretRedactionFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="some message",
            args=(),
            exc_info=None,
        )
        assert filt.filter(record) is True

    def test_handles_non_string_msg(self) -> None:
        filt = SecretRedactionFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg=12345,
            args=(),
            exc_info=None,
        )
        # Should not raise
        assert filt.filter(record) is True
        assert record.msg == 12345

    def test_redacts_secret_in_tuple_args(self) -> None:
        """Secrets in record.args (lazy formatting) must also be redacted."""
        filt = SecretRedactionFilter()
        secret = "sk_live_abc123xyz789def"
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="Connecting with api_key=%s",
            args=(f"api_key={secret}",),
            exc_info=None,
        )
        filt.filter(record)
        # The secret should be redacted in the args tuple
        assert secret not in record.args[0]
        assert "***REDACTED***" in record.args[0]

    def test_redacts_secret_in_dict_args(self) -> None:
        """Secrets in dict-style record.args must also be redacted."""
        filt = SecretRedactionFilter()
        secret = "sk_live_abc123xyz789def"
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="test.py",
            lineno=1,
            msg="key=%(key)s",
            args=None,
            exc_info=None,
        )
        # Assign dict args after construction to avoid LogRecord __init__ issue
        record.args = {"key": f"token={secret}"}
        filt.filter(record)
        assert secret not in record.args["key"]
        assert "***REDACTED***" in record.args["key"]


# ---------------------------------------------------------------------------
# Config validation tests
# ---------------------------------------------------------------------------


class TestValidateConfig:
    """Test config validation logic."""

    def test_missing_synth_api_key_returns_false(self) -> None:
        config = MagicMock()
        config.synth_api_key = ""
        config.polygon_api_key = "poly123"
        config.uw_api_key = "uw123"
        config.poly_api_key = "pk123"

        result = _validate_config(config)
        assert result is False

    def test_valid_config_returns_true(self) -> None:
        config = MagicMock()
        config.synth_api_key = "synth_key_12345678"
        config.polygon_api_key = "poly_key_12345678"
        config.uw_api_key = "uw_key_12345678"
        config.poly_api_key = "poly_api_key_123"

        result = _validate_config(config)
        assert result is True

    def test_optional_keys_missing_still_passes(self) -> None:
        config = MagicMock()
        config.synth_api_key = "synth_key_12345678"
        config.polygon_api_key = ""
        config.uw_api_key = ""
        config.poly_api_key = ""

        result = _validate_config(config)
        assert result is True


# ---------------------------------------------------------------------------
# Capital loading tests
# ---------------------------------------------------------------------------


class TestLoadOrCreateCapital:
    """Test capital state loading from DB or fresh creation."""

    @pytest.mark.asyncio
    async def test_creates_fresh_when_no_ledger(self) -> None:
        db_store = AsyncMock()
        db_store.get_capital_ledger = AsyncMock(return_value=[])

        state = await _load_or_create_capital(db_store, 10000.0)

        assert state.total_equity == 10000.0
        assert state.reserve == 10000.0
        assert state.starting_capital == 10000.0
        assert state.peak_equity == 10000.0

    @pytest.mark.asyncio
    async def test_reconciles_from_existing_ledger(self) -> None:
        db_store = AsyncMock()
        db_store.get_capital_ledger = AsyncMock(
            return_value=[{"id": 1, "amount": 5000.0}]
        )
        db_store.reconcile_balance = AsyncMock(
            return_value=(True, 8500.0, 8500.0)
        )

        state = await _load_or_create_capital(db_store, 10000.0)

        assert state.total_equity == 8500.0
        assert state.reserve == 8500.0

    @pytest.mark.asyncio
    async def test_reconciles_inconsistent_balance(self) -> None:
        """Even when inconsistent, uses the computed balance."""
        db_store = AsyncMock()
        db_store.get_capital_ledger = AsyncMock(
            return_value=[{"id": 1}]
        )
        db_store.reconcile_balance = AsyncMock(
            return_value=(False, 9000.0, 9500.0)
        )

        state = await _load_or_create_capital(db_store, 10000.0)

        # Uses computed balance, not recorded
        assert state.total_equity == 9000.0


# ---------------------------------------------------------------------------
# Logging setup test
# ---------------------------------------------------------------------------


class TestConfigureLogging:
    """Test logging configuration."""

    def test_configure_logging_sets_level(self) -> None:
        _configure_logging("DEBUG")
        root = logging.getLogger()
        assert root.level == logging.DEBUG
        # Clean up
        root.handlers.clear()

    def test_configure_logging_with_invalid_level_defaults(self) -> None:
        _configure_logging("INVALID_LEVEL")
        root = logging.getLogger()
        # Should default to INFO
        assert root.level == logging.INFO
        root.handlers.clear()


# ---------------------------------------------------------------------------
# Integration: run() with mocks (smoke test)
# ---------------------------------------------------------------------------


class TestRunSmoke:
    """Smoke test that run() handles missing config gracefully."""

    @pytest.mark.asyncio
    async def test_run_aborts_on_missing_synth_key(self) -> None:
        """run() should return early when SYNTH_API_KEY is empty."""
        with patch.dict(
            "os.environ",
            {"SYNTH_API_KEY": ""},
            clear=False,
        ):
            with patch(
                "p500.main.AppConfig"
            ) as mock_config_cls:
                mock_config = MagicMock()
                mock_config.synth_api_key = ""
                mock_config.log_level = "WARNING"
                mock_config.db_path = "data/p500.db"
                mock_config_cls.return_value = mock_config

                from p500.main import run

                # Should return without error (just logs and exits)
                await run()
