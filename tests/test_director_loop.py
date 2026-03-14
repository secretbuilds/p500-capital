"""Tests for DirectorLoop: 3-mode async decision cycle."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from p500.capital.state import CapitalState
from p500.director.loop import (
    MONITORING_PULSE_SECONDS,
    STRATEGIC_REVIEW_HOUR,
    STRATEGIC_REVIEW_MINUTE,
    MAX_LLM_RETRIES,
    DirectorLoop,
)
from p500.llm.client import LLMResponse
from p500.messages import (
    DirectorReport,
    HumanDirective,
    SystemEvent,
    TraderReport,
)
from p500.risk.circuit_breakers import CircuitBreakerState
from p500.risk.heat import HeatZone


# ── Fixtures ────────────────────────────────────────────────────


def _make_capital_state(**overrides: object) -> CapitalState:
    defaults = {
        "total_equity": 10_000.0,
        "reserve": 6_000.0,
        "allocated": {},
        "deployed": {},
        "peak_equity": 10_000.0,
        "starting_capital": 10_000.0,
        "realized_pnl": 0.0,
    }
    defaults.update(overrides)
    return CapitalState(**defaults)


def _make_breaker_state(**overrides: object) -> CircuitBreakerState:
    defaults = {
        "daily_loss_pct": 0.0,
        "halt_until": None,
        "consecutive_losing_days": 0,
        "rolling_brier": 0.0,
        "vix_halt": False,
        "breakers_fired": (),
    }
    defaults.update(overrides)
    return CircuitBreakerState(**defaults)


def _make_llm_response(
    content: str = "All looks good.",
    tool_calls: tuple = (),
) -> LLMResponse:
    return LLMResponse(content=content, tool_calls=tool_calls)


@pytest.fixture()
def capital_state() -> CapitalState:
    return _make_capital_state()


@pytest.fixture()
def breaker_state() -> CircuitBreakerState:
    return _make_breaker_state()


@pytest.fixture()
def mock_llm() -> AsyncMock:
    llm = AsyncMock()
    llm.call = AsyncMock(return_value=_make_llm_response())
    return llm


@pytest.fixture()
def mock_pool() -> MagicMock:
    pool = MagicMock()
    pool.list_traders = MagicMock(return_value=[])
    pool.kill = AsyncMock(return_value={"trader_id": "t1", "reason": "test"})
    pool.pause = AsyncMock()
    pool.resume = AsyncMock()
    pool.stop_all = AsyncMock()
    return pool


@pytest.fixture()
def mock_knowledge() -> MagicMock:
    kg = MagicMock()
    kg.search = MagicMock(return_value=[])
    kg.write_node = MagicMock()
    return kg


@pytest.fixture()
def mock_db_store() -> AsyncMock:
    db = AsyncMock()
    db.insert_director_decision = AsyncMock(return_value=1)
    db.get_trades_by_trader = AsyncMock(return_value=[])
    db.get_portfolio_history = AsyncMock(return_value=[])
    return db


@pytest.fixture()
def mock_context_builder() -> MagicMock:
    from p500.director.context import build_context

    return build_context


@pytest.fixture()
def report_queue() -> asyncio.Queue:
    return asyncio.Queue()


@pytest.fixture()
def directive_queue() -> asyncio.Queue:
    return asyncio.Queue()


@pytest.fixture()
def system_event_queue() -> asyncio.Queue:
    return asyncio.Queue()


@pytest.fixture()
def director_loop(
    mock_llm: AsyncMock,
    mock_pool: MagicMock,
    capital_state: CapitalState,
    breaker_state: CircuitBreakerState,
    mock_knowledge: MagicMock,
    mock_db_store: AsyncMock,
    mock_context_builder: MagicMock,
    report_queue: asyncio.Queue,
    directive_queue: asyncio.Queue,
    system_event_queue: asyncio.Queue,
) -> DirectorLoop:
    return DirectorLoop(
        llm_client=mock_llm,
        pool=mock_pool,
        capital_state_getter=lambda: capital_state,
        capital_state_setter=lambda _cs: None,
        heat_zone_getter=lambda: HeatZone.GREEN,
        breaker_state_getter=lambda: breaker_state,
        breaker_state_setter=lambda _bs: None,
        knowledge=mock_knowledge,
        db_store=mock_db_store,
        context_builder=mock_context_builder,
        report_queue=report_queue,
        directive_queue=directive_queue,
        system_event_queue=system_event_queue,
    )


# ── Monitoring pulse: basic ──────────────────────────────────────


class TestMonitoringPulse:
    @pytest.mark.asyncio()
    async def test_drains_queues_and_emits_event(
        self,
        director_loop: DirectorLoop,
        report_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """Monitoring pulse drains report queue and emits a SystemEvent."""
        # Add a report to the queue
        report = TraderReport(
            trader_id="momentum_1",
            report_type="heartbeat",
            details={"status": "ok"},
            timestamp=datetime.now(tz=timezone.utc),
        )
        await report_queue.put(report)

        result = await director_loop.run_monitoring_pulse()

        # Queue should be drained
        assert report_queue.empty()
        # Should return a summary dict
        assert isinstance(result, dict)
        assert result.get("type") == "monitoring_pulse"
        # Should emit a SystemEvent
        assert not system_event_queue.empty()

    @pytest.mark.asyncio()
    async def test_logs_decision_to_db(
        self,
        director_loop: DirectorLoop,
        mock_db_store: AsyncMock,
    ) -> None:
        """Monitoring pulse logs a decision to the director_decisions table."""
        await director_loop.run_monitoring_pulse()

        mock_db_store.insert_director_decision.assert_called_once()
        call_kwargs = mock_db_store.insert_director_decision.call_args.kwargs
        assert call_kwargs["decision_type"] == "monitoring_pulse"

    @pytest.mark.asyncio()
    async def test_board_directive_triggers_response(
        self,
        director_loop: DirectorLoop,
        directive_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """When Board sends a directive, monitoring pulse processes it."""
        directive = HumanDirective(
            text="Reduce TSLA exposure",
            timestamp=datetime.now(tz=timezone.utc),
        )
        await directive_queue.put(directive)

        result = await director_loop.run_monitoring_pulse()

        assert directive_queue.empty()
        assert "directives_received" in result
        assert result["directives_received"] == 1

    @pytest.mark.asyncio()
    async def test_circuit_breaker_trip_escalates_to_emergency(
        self,
        mock_llm: AsyncMock,
        mock_pool: MagicMock,
        mock_knowledge: MagicMock,
        mock_db_store: AsyncMock,
        mock_context_builder: MagicMock,
        report_queue: asyncio.Queue,
        directive_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """When circuit breaker is tripped, monitoring pulse escalates."""
        tripped_breaker = _make_breaker_state(
            daily_loss_pct=0.12,
            breakers_fired=("daily_loss_10pct",),
            halt_until="2099-12-31T23:59:59+00:00",
        )

        loop = DirectorLoop(
            llm_client=mock_llm,
            pool=mock_pool,
            capital_state_getter=lambda: _make_capital_state(),
            capital_state_setter=lambda _cs: None,
            heat_zone_getter=lambda: HeatZone.RED,
            breaker_state_getter=lambda: tripped_breaker,
            breaker_state_setter=lambda _bs: None,
            knowledge=mock_knowledge,
            db_store=mock_db_store,
            context_builder=mock_context_builder,
            report_queue=report_queue,
            directive_queue=directive_queue,
            system_event_queue=system_event_queue,
        )

        result = await loop.run_monitoring_pulse()

        # Should have escalated to emergency
        assert result.get("escalated_to_emergency") is True


# ── Strategic review ─────────────────────────────────────────────


class TestStrategicReview:
    @pytest.mark.asyncio()
    async def test_calls_llm_and_returns_summary(
        self,
        director_loop: DirectorLoop,
        mock_llm: AsyncMock,
        mock_db_store: AsyncMock,
    ) -> None:
        """Strategic review calls LLM and returns a summary dict."""
        result = await director_loop.run_strategic_review()

        assert isinstance(result, dict)
        assert result.get("type") == "strategic_review"
        mock_llm.call.assert_called_once()

    @pytest.mark.asyncio()
    async def test_processes_tool_calls(
        self,
        director_loop: DirectorLoop,
        mock_llm: AsyncMock,
        mock_db_store: AsyncMock,
    ) -> None:
        """Strategic review processes tool calls from LLM response."""
        # First call returns tool calls, second returns final text
        tool_call = {
            "name": "get_portfolio_summary",
            "arguments": "{}",
        }
        mock_llm.call = AsyncMock(
            side_effect=[
                _make_llm_response(
                    content="Let me check the portfolio.",
                    tool_calls=(tool_call,),
                ),
                _make_llm_response(
                    content="Portfolio looks healthy. No changes needed.",
                ),
            ]
        )

        result = await director_loop.run_strategic_review()

        assert result.get("type") == "strategic_review"
        # LLM should be called at least twice (initial + continuation)
        assert mock_llm.call.call_count >= 2

    @pytest.mark.asyncio()
    async def test_logs_decision_to_db(
        self,
        director_loop: DirectorLoop,
        mock_db_store: AsyncMock,
    ) -> None:
        """Strategic review logs a decision to the database."""
        await director_loop.run_strategic_review()

        mock_db_store.insert_director_decision.assert_called_once()
        call_kwargs = mock_db_store.insert_director_decision.call_args.kwargs
        assert call_kwargs["decision_type"] == "strategic_review"

    @pytest.mark.asyncio()
    async def test_emits_director_report_event(
        self,
        director_loop: DirectorLoop,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """Strategic review emits a DirectorReport via SystemEvent."""
        await director_loop.run_strategic_review()

        assert not system_event_queue.empty()
        event = await system_event_queue.get()
        assert isinstance(event, SystemEvent)
        assert event.event_type == "director_report"

    @pytest.mark.asyncio()
    async def test_drains_accumulated_reports(
        self,
        director_loop: DirectorLoop,
        report_queue: asyncio.Queue,
    ) -> None:
        """Strategic review drains all accumulated trader reports."""
        for i in range(5):
            report = TraderReport(
                trader_id=f"trader_{i}",
                report_type="cycle_complete",
                details={"pnl": 10.0 * i},
                timestamp=datetime.now(tz=timezone.utc),
            )
            await report_queue.put(report)

        await director_loop.run_strategic_review()

        assert report_queue.empty()


# ── Emergency override ───────────────────────────────────────────


class TestEmergencyOverride:
    @pytest.mark.asyncio()
    async def test_halt_trigger_pauses_all(
        self,
        director_loop: DirectorLoop,
        mock_pool: MagicMock,
        mock_db_store: AsyncMock,
    ) -> None:
        """Emergency override with 'halt' trigger stops all trading."""
        result = await director_loop.run_emergency_override("halt")

        assert isinstance(result, dict)
        assert result.get("type") == "emergency_override"
        assert result.get("trigger") == "halt"
        mock_pool.stop_all.assert_called_once()

    @pytest.mark.asyncio()
    async def test_kill_trader_trigger(
        self,
        director_loop: DirectorLoop,
        mock_pool: MagicMock,
    ) -> None:
        """Emergency override with 'kill trader-2' kills the specific trader."""
        result = await director_loop.run_emergency_override("kill trader-2")

        assert result.get("type") == "emergency_override"
        mock_pool.kill.assert_called_once()

    @pytest.mark.asyncio()
    async def test_circuit_breaker_trigger(
        self,
        director_loop: DirectorLoop,
        mock_pool: MagicMock,
    ) -> None:
        """Emergency override on circuit breaker stops all."""
        result = await director_loop.run_emergency_override(
            "circuit_breaker: daily_loss_10pct"
        )

        assert result.get("type") == "emergency_override"
        mock_pool.stop_all.assert_called_once()

    @pytest.mark.asyncio()
    async def test_logs_to_db(
        self,
        director_loop: DirectorLoop,
        mock_db_store: AsyncMock,
    ) -> None:
        """Emergency override logs to director_decisions table."""
        await director_loop.run_emergency_override("halt")

        mock_db_store.insert_director_decision.assert_called_once()
        call_kwargs = mock_db_store.insert_director_decision.call_args.kwargs
        assert call_kwargs["decision_type"] == "emergency_override"
        assert "halt" in call_kwargs["reasoning"]

    @pytest.mark.asyncio()
    async def test_emits_system_event(
        self,
        director_loop: DirectorLoop,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """Emergency override emits a SystemEvent to TUI."""
        await director_loop.run_emergency_override("halt")

        assert not system_event_queue.empty()
        event = await system_event_queue.get()
        assert isinstance(event, SystemEvent)
        assert event.event_type == "director_report"


# ── LLM failure handling ─────────────────────────────────────────


class TestLLMFailureHandling:
    @pytest.mark.asyncio()
    async def test_retries_up_to_max_then_notifies_board(
        self,
        director_loop: DirectorLoop,
        mock_llm: AsyncMock,
        system_event_queue: asyncio.Queue,
    ) -> None:
        """LLM failure retries MAX_LLM_RETRIES times then notifies Board."""
        mock_llm.call = AsyncMock(
            side_effect=RuntimeError("LLM unavailable")
        )

        result = await director_loop.run_strategic_review()

        assert mock_llm.call.call_count == MAX_LLM_RETRIES
        assert result.get("llm_error") is True

        # Should emit a Board notification event
        found_error_event = False
        while not system_event_queue.empty():
            event = await system_event_queue.get()
            if event.event_type == "llm_failure":
                found_error_event = True
                break
        assert found_error_event, "Expected an llm_failure SystemEvent"


# ── Constants ────────────────────────────────────────────────────


class TestConstants:
    def test_monitoring_pulse_seconds(self) -> None:
        assert MONITORING_PULSE_SECONDS == 900

    def test_strategic_review_time(self) -> None:
        assert STRATEGIC_REVIEW_HOUR == 16
        assert STRATEGIC_REVIEW_MINUTE == 30

    def test_max_llm_retries(self) -> None:
        assert MAX_LLM_RETRIES == 3
