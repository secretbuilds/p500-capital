"""Tests for TraderRunner 5-minute async run loop."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from p500.capital.state import CapitalState
from p500.execution.paper import PaperOrder, PaperTradingEngine
from p500.messages import DirectorCommand, SystemEvent, TraderReport
from p500.risk.heat import HeatZone
from p500.traders.config import TraderConfig
from p500.traders.runner import TraderRunner


# ---------------------------------------------------------------------------
# Fixtures / helpers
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


def _make_config(*, paused: bool = False) -> TraderConfig:
    return TraderConfig(
        trader_id="test-trader-01",
        strategy_name="synth_edge",
        ticker="AAPL",
        contract_type="up_down",
        entry_window_start="00:00",
        entry_window_end="23:59",
        paused=paused,
    )


def _make_capital_state() -> CapitalState:
    return CapitalState(
        total_equity=100_000.0,
        reserve=30_000.0,
        peak_equity=100_000.0,
        starting_capital=100_000.0,
    )


def _make_synth_client(
    *,
    percentiles: list | None = None,
    lp_probs: dict | None = None,
    up_down: float | None = None,
) -> MagicMock:
    """Build a mock SynthWSClient with canned cache data."""
    client = MagicMock()
    client.get_percentiles.return_value = (
        percentiles if percentiles is not None else _PERCENTILES
    )
    client.get_lp_probs.return_value = (
        lp_probs if lp_probs is not None else {"probability": 0.60}
    )
    client.get_up_down.return_value = up_down if up_down is not None else 0.65
    return client


def _make_polymarket_client(*, price: float | None = 0.50) -> MagicMock:
    client = MagicMock()
    client.get_price_for_ticker.return_value = price
    return client


def _make_massive_client(*, gap_pct: float | None = None) -> MagicMock:
    client = MagicMock()
    indicators = {"rsi_14": None, "sma_50": None, "sma_200": None, "sma_crossover": False}
    client.get_technical_indicators.return_value = indicators
    if gap_pct is not None:
        signal = MagicMock()
        signal.gap_pct = gap_pct
        client.get_premarket_signal.return_value = signal
    else:
        client.get_premarket_signal.return_value = None
    return client


def _make_uw_client(*, sentiment: str = "neutral") -> MagicMock:
    client = MagicMock()
    client.get_flow_sentiment = AsyncMock(return_value=sentiment)
    return client


def _make_paper_engine() -> MagicMock:
    engine = MagicMock(spec=PaperTradingEngine)
    order = PaperOrder(
        order_id="order-001",
        ticker="AAPL",
        contract_type="up_down",
        side="YES",
        price=0.50,
        size=100.0,
        trader_id="test-trader-01",
        timestamp="2026-01-01T00:00:00+00:00",
        status="pending",
    )
    engine.submit_order = AsyncMock(return_value=order)
    return engine


def _build_runner(
    *,
    config: TraderConfig | None = None,
    synth_client: MagicMock | None = None,
    polymarket_client: MagicMock | None = None,
    massive_client: MagicMock | None = None,
    uw_client: MagicMock | None = None,
    paper_engine: MagicMock | None = None,
    capital_state: CapitalState | None = None,
    heat_zone: HeatZone = HeatZone.GREEN,
) -> tuple[TraderRunner, asyncio.Queue, asyncio.Queue, asyncio.Queue]:
    report_queue: asyncio.Queue = asyncio.Queue()
    command_queue: asyncio.Queue = asyncio.Queue()
    system_event_queue: asyncio.Queue = asyncio.Queue()

    runner = TraderRunner(
        config=config or _make_config(),
        synth_client=synth_client or _make_synth_client(),
        polymarket_client=polymarket_client or _make_polymarket_client(),
        massive_client=massive_client or _make_massive_client(),
        uw_client=uw_client or _make_uw_client(),
        paper_engine=paper_engine or _make_paper_engine(),
        capital_state_getter=lambda: capital_state or _make_capital_state(),
        heat_zone_getter=lambda: heat_zone,
        report_queue=report_queue,
        command_queue=command_queue,
        system_event_queue=system_event_queue,
    )
    return runner, report_queue, command_queue, system_event_queue


# ---------------------------------------------------------------------------
# Tests: run_cycle with valid data produces trade_executed
# ---------------------------------------------------------------------------


class TestRunCycleValidData:
    """run_cycle with valid mock data evaluates strategy and reports."""

    @pytest.mark.asyncio
    async def test_produces_trader_report(self) -> None:
        runner, report_q, _, _ = _build_runner()
        report = await runner.run_cycle()
        assert isinstance(report, TraderReport)
        assert report.trader_id == "test-trader-01"

    @pytest.mark.asyncio
    async def test_report_sent_to_queue(self) -> None:
        runner, report_q, _, _ = _build_runner()
        await runner.run_cycle()
        assert not report_q.empty()
        queued_report = report_q.get_nowait()
        assert isinstance(queued_report, TraderReport)

    @pytest.mark.asyncio
    async def test_system_event_sent(self) -> None:
        runner, _, _, event_q = _build_runner()
        await runner.run_cycle()
        assert not event_q.empty()
        event = event_q.get_nowait()
        assert isinstance(event, SystemEvent)

    @pytest.mark.asyncio
    async def test_report_type_is_trade_executed_or_skipped(self) -> None:
        runner, report_q, _, _ = _build_runner()
        report = await runner.run_cycle()
        assert report.report_type in ("trade_executed", "trade_skipped")


# ---------------------------------------------------------------------------
# Tests: missing data produces trade_skipped
# ---------------------------------------------------------------------------


class TestRunCycleMissingData:
    """run_cycle with missing critical data produces trade_skipped."""

    @pytest.mark.asyncio
    async def test_missing_percentiles_skips(self) -> None:
        synth = _make_synth_client(percentiles=None)
        synth.get_percentiles.return_value = None
        runner, _, _, _ = _build_runner(synth_client=synth)
        report = await runner.run_cycle()
        assert report.report_type == "trade_skipped"
        assert "percentiles" in report.details.get("reason", "").lower()

    @pytest.mark.asyncio
    async def test_missing_market_price_skips(self) -> None:
        poly = _make_polymarket_client(price=None)
        runner, _, _, _ = _build_runner(polymarket_client=poly)
        report = await runner.run_cycle()
        assert report.report_type == "trade_skipped"
        assert "market_price" in report.details.get("reason", "").lower()


# ---------------------------------------------------------------------------
# Tests: paused trader
# ---------------------------------------------------------------------------


class TestPausedTrader:
    """Paused trader sends heartbeat, doesn't trade."""

    @pytest.mark.asyncio
    async def test_paused_config_sends_heartbeat(self) -> None:
        config = _make_config(paused=True)
        runner, _, _, _ = _build_runner(config=config)
        report = await runner.run_cycle()
        assert report.report_type == "heartbeat"

    @pytest.mark.asyncio
    async def test_paused_does_not_call_strategy(self) -> None:
        config = _make_config(paused=True)
        runner, _, _, _ = _build_runner(config=config)
        with patch(
            "p500.traders.runner.evaluate"
        ) as mock_eval:
            await runner.run_cycle()
            mock_eval.assert_not_called()

    @pytest.mark.asyncio
    async def test_paused_does_not_submit_order(self) -> None:
        config = _make_config(paused=True)
        engine = _make_paper_engine()
        runner, _, _, _ = _build_runner(config=config, paper_engine=engine)
        await runner.run_cycle()
        engine.submit_order.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: outside entry window
# ---------------------------------------------------------------------------


class TestOutsideEntryWindow:
    """Outside entry window sends heartbeat, doesn't trade."""

    @pytest.mark.asyncio
    async def test_outside_window_sends_heartbeat(self) -> None:
        config = TraderConfig(
            trader_id="test-trader-01",
            strategy_name="synth_edge",
            ticker="AAPL",
            contract_type="up_down",
            entry_window_start="03:00",
            entry_window_end="03:01",
        )
        runner, _, _, _ = _build_runner(config=config)
        # Use a fixed time outside the window
        with patch("p500.traders.runner._current_time_str", return_value="12:00"):
            report = await runner.run_cycle()
        assert report.report_type == "heartbeat"

    @pytest.mark.asyncio
    async def test_inside_window_proceeds(self) -> None:
        config = TraderConfig(
            trader_id="test-trader-01",
            strategy_name="synth_edge",
            ticker="AAPL",
            contract_type="up_down",
            entry_window_start="00:00",
            entry_window_end="23:59",
        )
        runner, _, _, _ = _build_runner(config=config)
        report = await runner.run_cycle()
        # Should proceed to trade evaluation, not heartbeat
        assert report.report_type in ("trade_executed", "trade_skipped")


# ---------------------------------------------------------------------------
# Tests: command queue processing
# ---------------------------------------------------------------------------


class TestCommandQueue:
    """Command queue: pause command sets paused flag."""

    @pytest.mark.asyncio
    async def test_pause_command_sets_paused(self) -> None:
        runner, _, cmd_q, _ = _build_runner()
        assert runner.paused is False

        cmd = DirectorCommand(
            command="pause",
            payload={"trader_id": "test-trader-01"},
            timestamp=datetime.now(tz=timezone.utc),
        )
        await cmd_q.put(cmd)
        await runner.run_cycle()

        assert runner.paused is True

    @pytest.mark.asyncio
    async def test_resume_command_clears_paused(self) -> None:
        config = _make_config(paused=True)
        runner, _, cmd_q, _ = _build_runner(config=config)
        assert runner.paused is True

        cmd = DirectorCommand(
            command="resume",
            payload={"trader_id": "test-trader-01"},
            timestamp=datetime.now(tz=timezone.utc),
        )
        await cmd_q.put(cmd)
        await runner.run_cycle()

        assert runner.paused is False

    @pytest.mark.asyncio
    async def test_kill_command_sets_stopped(self) -> None:
        runner, _, cmd_q, _ = _build_runner()

        cmd = DirectorCommand(
            command="kill",
            payload={"trader_id": "test-trader-01"},
            timestamp=datetime.now(tz=timezone.utc),
        )
        await cmd_q.put(cmd)
        await runner.run_cycle()

        assert runner.stopped is True


# ---------------------------------------------------------------------------
# Tests: exception in strategy doesn't crash loop
# ---------------------------------------------------------------------------


class TestStrategyException:
    """Exception in strategy doesn't crash loop."""

    @pytest.mark.asyncio
    async def test_strategy_error_produces_error_report(self) -> None:
        runner, _, _, _ = _build_runner()
        with patch(
            "p500.traders.runner.evaluate",
            side_effect=ValueError("boom"),
        ):
            report = await runner.run_cycle()
        assert report.report_type == "trade_skipped"
        assert "boom" in report.details.get("reason", "")

    @pytest.mark.asyncio
    async def test_strategy_error_does_not_raise(self) -> None:
        runner, _, _, _ = _build_runner()
        with patch(
            "p500.traders.runner.evaluate",
            side_effect=RuntimeError("kaboom"),
        ):
            # Should not raise
            report = await runner.run_cycle()
            assert isinstance(report, TraderReport)


# ---------------------------------------------------------------------------
# Tests: start / stop lifecycle
# ---------------------------------------------------------------------------


class TestLifecycle:
    """start/stop lifecycle management."""

    @pytest.mark.asyncio
    async def test_stop_sets_stopped_flag(self) -> None:
        runner, _, _, _ = _build_runner()
        assert runner.stopped is False
        await runner.stop()
        assert runner.stopped is True

    @pytest.mark.asyncio
    async def test_start_runs_cycles_until_stopped(self) -> None:
        runner, report_q, _, _ = _build_runner()
        cycle_count = 0

        original_run_cycle = runner.run_cycle

        async def counting_cycle() -> TraderReport:
            nonlocal cycle_count
            cycle_count += 1
            if cycle_count >= 2:
                await runner.stop()
            return await original_run_cycle()

        runner.run_cycle = counting_cycle  # type: ignore[assignment]

        # Patch sleep to be instant
        with patch("p500.traders.runner.CYCLE_INTERVAL_SECONDS", 0.0):
            await runner.start()

        assert cycle_count >= 2
        assert runner.stopped is True
