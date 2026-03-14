"""Tests for TraderPool lifecycle manager."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from p500.traders.config import TraderConfig, validate_config, with_changes
from p500.traders.pool import TraderPool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _make_pool(**overrides: object) -> TraderPool:
    """Create a TraderPool with mock dependencies."""
    defaults: dict = {
        "synth_client": MagicMock(),
        "polymarket_client": MagicMock(),
        "massive_client": MagicMock(),
        "uw_client": MagicMock(),
        "paper_engine": MagicMock(),
        "capital_state_getter": MagicMock(return_value=MagicMock()),
        "heat_zone_getter": MagicMock(return_value=MagicMock()),
        "report_queue": asyncio.Queue(),
        "system_event_queue": asyncio.Queue(),
        "db_store": None,
        "llm_client": None,
    }
    defaults.update(overrides)
    return TraderPool(**defaults)


# ---------------------------------------------------------------------------
# Spawn
# ---------------------------------------------------------------------------


class TestSpawn:
    """spawn() creates a task, stores it in the registry, returns trader_id."""

    @pytest.mark.asyncio
    async def test_spawn_returns_trader_id(self) -> None:
        pool = _make_pool()
        config = _make_config()
        trader_id = await pool.spawn(config)
        assert trader_id == "t-001"

    @pytest.mark.asyncio
    async def test_spawn_creates_registry_entry(self) -> None:
        pool = _make_pool()
        config = _make_config()
        trader_id = await pool.spawn(config)
        entry = pool.get_trader(trader_id)
        assert entry is not None
        assert entry["trader_id"] == "t-001"
        assert entry["status"] == "active"
        assert entry["config"] == config

    @pytest.mark.asyncio
    async def test_spawn_creates_asyncio_task(self) -> None:
        pool = _make_pool()
        config = _make_config()
        trader_id = await pool.spawn(config)
        entry = pool.get_trader(trader_id)
        assert isinstance(entry["task"], asyncio.Task)
        # Cleanup
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_spawn_at_cap_raises(self) -> None:
        pool = _make_pool()
        # Spawn 8 traders (the max)
        for i in range(8):
            config = _make_config(trader_id=f"t-{i:03d}")
            await pool.spawn(config)

        # The 9th should raise
        config = _make_config(trader_id="t-overflow")
        with pytest.raises(RuntimeError, match="MAX_CONCURRENT_TRADERS"):
            await pool.spawn(config)

        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_spawn_validates_config(self) -> None:
        pool = _make_pool()
        bad_config = _make_config(min_edge=0.001)  # invalid
        with pytest.raises(ValueError, match="min_edge"):
            await pool.spawn(bad_config)

    @pytest.mark.asyncio
    async def test_spawn_duplicate_trader_id_raises(self) -> None:
        pool = _make_pool()
        config = _make_config(trader_id="t-dup")
        await pool.spawn(config)
        with pytest.raises(RuntimeError, match="already exists"):
            await pool.spawn(config)
        await pool.stop_all()


# ---------------------------------------------------------------------------
# Kill
# ---------------------------------------------------------------------------


class TestKill:
    """kill() stops a trader and marks it killed."""

    @pytest.mark.asyncio
    async def test_kill_marks_killed(self) -> None:
        pool = _make_pool()
        config = _make_config()
        trader_id = await pool.spawn(config)
        result = await pool.kill(trader_id, reason="test")
        assert result["trader_id"] == trader_id
        assert result["reason"] == "test"
        assert result["final_status"] == "killed"

    @pytest.mark.asyncio
    async def test_kill_updates_registry_status(self) -> None:
        pool = _make_pool()
        config = _make_config()
        trader_id = await pool.spawn(config)
        await pool.kill(trader_id, reason="done")
        entry = pool.get_trader(trader_id)
        assert entry["status"] == "killed"

    @pytest.mark.asyncio
    async def test_kill_unknown_trader_raises(self) -> None:
        pool = _make_pool()
        with pytest.raises(KeyError, match="not found"):
            await pool.kill("t-nonexistent")

    @pytest.mark.asyncio
    async def test_kill_frees_capacity(self) -> None:
        """After killing a trader, we can spawn a replacement."""
        pool = _make_pool()
        configs = []
        for i in range(8):
            cfg = _make_config(trader_id=f"t-{i:03d}")
            await pool.spawn(cfg)
            configs.append(cfg)

        # At cap -- kill one
        await pool.kill("t-000", reason="making room")

        # Should be able to spawn again
        new_cfg = _make_config(trader_id="t-replacement")
        trader_id = await pool.spawn(new_cfg)
        assert trader_id == "t-replacement"

        await pool.stop_all()


# ---------------------------------------------------------------------------
# Adjust
# ---------------------------------------------------------------------------


class TestAdjust:
    """adjust() applies immutable config changes and sends command."""

    @pytest.mark.asyncio
    async def test_adjust_returns_new_config(self) -> None:
        pool = _make_pool()
        original = _make_config()
        await pool.spawn(original)
        new_config = await pool.adjust("t-001", kelly_base=0.30)
        assert new_config.kelly_base == 0.30
        assert new_config is not original

    @pytest.mark.asyncio
    async def test_adjust_original_unchanged(self) -> None:
        pool = _make_pool()
        original = _make_config()
        await pool.spawn(original)
        await pool.adjust("t-001", kelly_base=0.30)
        # The original config object is still the same
        assert original.kelly_base == 0.25
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_adjust_updates_registry(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        await pool.adjust("t-001", kelly_base=0.30)
        entry = pool.get_trader("t-001")
        assert entry["config"].kelly_base == 0.30
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_adjust_sends_command_to_queue(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        await pool.adjust("t-001", kelly_base=0.30)
        entry = pool.get_trader("t-001")
        cmd = entry["command_queue"].get_nowait()
        assert cmd.command == "adjust"
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_adjust_validates_new_config(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        with pytest.raises(ValueError, match="min_edge"):
            await pool.adjust("t-001", min_edge=0.001)
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_adjust_unknown_trader_raises(self) -> None:
        pool = _make_pool()
        with pytest.raises(KeyError, match="not found"):
            await pool.adjust("t-missing", kelly_base=0.30)


# ---------------------------------------------------------------------------
# Pause / Resume
# ---------------------------------------------------------------------------


class TestPauseResume:
    """pause() and resume() send commands via the trader's queue."""

    @pytest.mark.asyncio
    async def test_pause_sends_command(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        await pool.pause("t-001")
        entry = pool.get_trader("t-001")
        cmd = entry["command_queue"].get_nowait()
        assert cmd.command == "pause"
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_resume_sends_command(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        await pool.resume("t-001")
        entry = pool.get_trader("t-001")
        cmd = entry["command_queue"].get_nowait()
        assert cmd.command == "resume"
        await pool.stop_all()

    @pytest.mark.asyncio
    async def test_pause_unknown_trader_raises(self) -> None:
        pool = _make_pool()
        with pytest.raises(KeyError, match="not found"):
            await pool.pause("t-missing")

    @pytest.mark.asyncio
    async def test_resume_unknown_trader_raises(self) -> None:
        pool = _make_pool()
        with pytest.raises(KeyError, match="not found"):
            await pool.resume("t-missing")


# ---------------------------------------------------------------------------
# List / Get
# ---------------------------------------------------------------------------


class TestListAndGet:
    """list_traders and get_trader queries."""

    @pytest.mark.asyncio
    async def test_list_traders_all(self) -> None:
        pool = _make_pool()
        await pool.spawn(_make_config(trader_id="t-001"))
        await pool.spawn(_make_config(trader_id="t-002"))
        traders = pool.list_traders()
        assert len(traders) == 2

    @pytest.mark.asyncio
    async def test_list_traders_filter_active(self) -> None:
        pool = _make_pool()
        await pool.spawn(_make_config(trader_id="t-001"))
        await pool.spawn(_make_config(trader_id="t-002"))
        await pool.kill("t-001", reason="test")
        active = pool.list_traders(status_filter="active")
        assert len(active) == 1
        assert active[0]["trader_id"] == "t-002"

    @pytest.mark.asyncio
    async def test_list_traders_filter_killed(self) -> None:
        pool = _make_pool()
        await pool.spawn(_make_config(trader_id="t-001"))
        await pool.spawn(_make_config(trader_id="t-002"))
        await pool.kill("t-001", reason="test")
        killed = pool.list_traders(status_filter="killed")
        assert len(killed) == 1
        assert killed[0]["trader_id"] == "t-001"

    def test_get_trader_returns_none_for_unknown(self) -> None:
        pool = _make_pool()
        assert pool.get_trader("t-nonexistent") is None

    @pytest.mark.asyncio
    async def test_get_trader_returns_info(self) -> None:
        pool = _make_pool()
        config = _make_config()
        await pool.spawn(config)
        entry = pool.get_trader("t-001")
        assert entry is not None
        assert entry["trader_id"] == "t-001"
        assert entry["ticker"] == "AAPL"
        assert entry["contract_type"] == "up_down"
        assert entry["status"] == "active"
        assert entry["config"] == config
        await pool.stop_all()


# ---------------------------------------------------------------------------
# stop_all
# ---------------------------------------------------------------------------


class TestStopAll:
    """stop_all kills all active traders."""

    @pytest.mark.asyncio
    async def test_stop_all_kills_all_active(self) -> None:
        pool = _make_pool()
        for i in range(3):
            await pool.spawn(_make_config(trader_id=f"t-{i:03d}"))
        await pool.stop_all()
        active = pool.list_traders(status_filter="active")
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_stop_all_on_empty_pool(self) -> None:
        pool = _make_pool()
        await pool.stop_all()  # should not raise
