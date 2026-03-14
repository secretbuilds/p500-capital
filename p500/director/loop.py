"""DirectorLoop: 3-mode async cycle (monitoring/strategic/emergency).

The Director's brain. Runs three decision modes:
  1. Monitoring pulse — routine check every 15 minutes
  2. Strategic review — full analysis daily at 4:30 PM ET
  3. Emergency override — immediate action on circuit breaker or Board command

Uses ``claude -p`` CLI via LLMClient for AI decisions during strategic reviews.
All state transitions produce new objects (immutability contract).
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Final

from p500.capital.state import CapitalState
from p500.data.massive_client import MassiveClient
from p500.db.store import DatabaseStore
from p500.director.tools import DIRECTOR_TOOLS, execute_tool
from p500.llm.client import LLMClient, LLMResponse
from p500.llm.prompts import DIRECTOR_SYSTEM_PROMPT
from p500.messages import (
    DirectorReport,
    HumanDirective,
    SystemEvent,
    TraderReport,
)
from p500.memory.skill_graph import SkillGraph
from p500.risk.circuit_breakers import CircuitBreakerState, is_halted
from p500.traders.pool import TraderPool

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────

MONITORING_PULSE_SECONDS: Final[int] = 900       # 15 min
STRATEGIC_REVIEW_HOUR: Final[int] = 16            # 4 PM
STRATEGIC_REVIEW_MINUTE: Final[int] = 30          # 4:30 PM ET
MAX_LLM_RETRIES: Final[int] = 3
_LLM_RETRY_BASE_DELAY: Final[float] = 2.0        # seconds
_MAIN_LOOP_SLEEP: Final[float] = 10.0            # seconds


# ── DirectorLoop ─────────────────────────────────────────────────


class DirectorLoop:
    """Three-mode async decision loop for the Director agent.

    Modes:
        1. Monitoring pulse (every 15 min) — observe, no major actions
        2. Strategic review (daily ~4:30 PM ET) — full LLM analysis
        3. Emergency override (event-driven) — immediate protective action
    """

    def __init__(
        self,
        llm_client: LLMClient,
        pool: TraderPool,
        capital_state_getter: Callable[[], CapitalState],
        capital_state_setter: Callable[[CapitalState], None],
        heat_zone_getter: Callable,
        breaker_state_getter: Callable[[], CircuitBreakerState],
        breaker_state_setter: Callable[[CircuitBreakerState], None],
        knowledge: SkillGraph,
        db_store: DatabaseStore,
        context_builder: Callable,
        report_queue: asyncio.Queue,
        directive_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
        ws_manager: object | None = None,
        massive_client: MassiveClient | None = None,
    ) -> None:
        self._llm = llm_client
        self._pool = pool
        self._capital_state_getter = capital_state_getter
        self._capital_state_setter = capital_state_setter
        self._heat_zone_getter = heat_zone_getter
        self._breaker_state_getter = breaker_state_getter
        self._breaker_state_setter = breaker_state_setter
        self._knowledge = knowledge
        self._db = db_store
        self._context_builder = context_builder
        self._report_queue = report_queue
        self._directive_queue = directive_queue
        self._system_event_queue = system_event_queue
        self._ws_manager = ws_manager
        self._massive_client = massive_client

        self._stopped = False
        self._emergency_trigger: str | None = None
        self._last_pulse: datetime | None = None
        self._last_strategic_review: datetime | None = None

        # Accumulated reports/directives between cycles
        self._pending_reports: list[TraderReport] = []
        self._pending_directives: list[HumanDirective] = []

    # ── Queue draining ────────────────────────────────────────────

    def _drain_reports(self) -> list[TraderReport]:
        """Non-blocking drain of all TraderReports from the queue.

        Returns a new list; the queue is emptied.
        """
        reports: list[TraderReport] = []
        while True:
            try:
                report = self._report_queue.get_nowait()
                reports.append(report)
            except asyncio.QueueEmpty:
                break
        return reports

    def _drain_directives(self) -> list[HumanDirective]:
        """Non-blocking drain of all HumanDirectives from the queue.

        Returns a new list; the queue is emptied.
        """
        directives: list[HumanDirective] = []
        while True:
            try:
                directive = self._directive_queue.get_nowait()
                directives.append(directive)
            except asyncio.QueueEmpty:
                break
        return directives

    # ── Monitoring pulse ──────────────────────────────────────────

    async def run_monitoring_pulse(self) -> dict[str, Any]:
        """Routine check — observe portfolio state, handle directives.

        No spawn/kill/major allocation changes. Escalates to emergency
        if circuit breaker is tripped or Board sends urgent directive.

        Returns:
            Summary dict with type, timestamp, and pulse details.
        """
        now = datetime.now(tz=timezone.utc)
        logger.info("Running monitoring pulse at %s", now.isoformat())

        # Drain queues
        reports = self._drain_reports()
        directives = self._drain_directives()

        # Check circuit breaker state
        breaker_state = self._breaker_state_getter()
        breaker_tripped = is_halted(breaker_state, now.isoformat())

        if breaker_tripped:
            trigger = (
                f"circuit_breaker: {', '.join(breaker_state.breakers_fired)}"
                if breaker_state.breakers_fired
                else "circuit_breaker: halt_active"
            )
            emergency_result = await self.run_emergency_override(trigger)
            return {
                "type": "monitoring_pulse",
                "timestamp": now.isoformat(),
                "reports_drained": len(reports),
                "directives_received": len(directives),
                "escalated_to_emergency": True,
                "emergency_result": emergency_result,
            }

        # Handle Board directives (shortcut execution, no heavy LLM)
        directive_responses: list[str] = []
        for directive in directives:
            response = _handle_directive_shortcut(directive)
            directive_responses.append(response)

        # Read current capital state
        capital = self._capital_state_getter()
        heat_zone = self._heat_zone_getter()

        # Emit SystemEvent with current state
        await self._emit_system_event(
            event_type="monitoring_pulse",
            payload={
                "total_equity": capital.total_equity,
                "reserve": capital.reserve,
                "heat_zone": (
                    heat_zone.value
                    if hasattr(heat_zone, "value")
                    else str(heat_zone)
                ),
                "reports_drained": len(reports),
                "directives_received": len(directives),
            },
        )

        # Log decision to DB
        await self._log_decision(
            decision_type="monitoring_pulse",
            reasoning=(
                f"Routine pulse. {len(reports)} reports, "
                f"{len(directives)} directives. "
                f"Equity: ${capital.total_equity:,.2f}, "
                f"Heat: {heat_zone.value if hasattr(heat_zone, 'value') else heat_zone}"
            ),
            action_taken="observe",
            parameters=json.dumps({
                "reports_count": len(reports),
                "directives_count": len(directives),
            }),
        )

        return {
            "type": "monitoring_pulse",
            "timestamp": now.isoformat(),
            "reports_drained": len(reports),
            "directives_received": len(directives),
            "directive_responses": directive_responses,
            "equity": capital.total_equity,
            "heat_zone": (
                heat_zone.value
                if hasattr(heat_zone, "value")
                else str(heat_zone)
            ),
        }

    # ── Strategic review ──────────────────────────────────────────

    async def run_strategic_review(self) -> dict[str, Any]:
        """Full analysis with LLM — evaluate traders, market, decide actions.

        Calls LLM via llm_client.call() with context, processes tool calls
        in a multi-turn conversation, then emits a DirectorReport.

        Returns:
            Summary dict with type, timestamp, actions taken, and report.
        """
        now = datetime.now(tz=timezone.utc)
        logger.info("Running strategic review at %s", now.isoformat())

        # Drain all accumulated data
        reports = self._drain_reports()
        directives = self._drain_directives()

        # Query DB for day performance
        day_performance = await self._get_day_performance()

        # Read technical indicators from MassiveClient if available
        massive_data = self._get_massive_data()

        # Build comprehensive context
        capital = self._capital_state_getter()
        heat_zone = self._heat_zone_getter()

        portfolio_summary = {
            "total_equity": capital.total_equity,
            "deployment_pct": _deployment_pct(capital),
            "reserve_pct": _reserve_pct(capital),
            "heat_zone": (
                heat_zone.value
                if hasattr(heat_zone, "value")
                else str(heat_zone)
            ),
            "realized_pnl": capital.realized_pnl,
            "day_performance": day_performance,
            "active_traders": len(
                self._pool.list_traders(status_filter="active")
            ),
        }

        market_conditions = self._get_market_conditions()
        memories = self._get_relevant_memories()

        report_dicts = [
            {
                "trader_id": r.trader_id,
                "report_type": r.report_type,
                "details": dict(r.details),
                "timestamp": r.timestamp.isoformat(),
            }
            for r in reports
        ]

        directive_texts = [d.text for d in directives]

        context_messages = self._context_builder(
            reports=report_dicts,
            portfolio_summary=portfolio_summary,
            market_conditions=market_conditions,
            memories=memories,
            human_directives=directive_texts,
            massive_data=massive_data,
        )

        user_message = context_messages[0]["content"] if context_messages else ""

        # Call LLM with retry logic
        llm_response = await self._call_llm_with_retry(user_message)

        if llm_response is None:
            # LLM failed after retries — notify Board
            await self._emit_system_event(
                event_type="llm_failure",
                payload={"message": "LLM unavailable after retries"},
            )
            await self._log_decision(
                decision_type="strategic_review",
                reasoning="LLM unavailable after max retries",
                action_taken="none",
                parameters=None,
            )
            return {
                "type": "strategic_review",
                "timestamp": now.isoformat(),
                "llm_error": True,
                "reports_drained": len(reports),
            }

        # Process tool calls in multi-turn conversation
        final_content, actions_taken = await self._process_llm_conversation(
            llm_response, user_message
        )

        # Update skill graph if LLM suggests insights
        self._extract_and_store_insights(final_content)

        # Log decision
        await self._log_decision(
            decision_type="strategic_review",
            reasoning=final_content[:500],
            action_taken=json.dumps(actions_taken),
            parameters=json.dumps({
                "reports_count": len(reports),
                "directives_count": len(directives),
            }),
        )

        # Emit DirectorReport via SystemEvent
        director_report = DirectorReport(
            summary=final_content[:1000],
            actions=tuple(actions_taken),
            timestamp=now,
        )
        await self._emit_system_event(
            event_type="director_report",
            payload={
                "summary": director_report.summary,
                "actions_count": len(director_report.actions),
            },
        )

        return {
            "type": "strategic_review",
            "timestamp": now.isoformat(),
            "reports_drained": len(reports),
            "directives_received": len(directives),
            "actions_taken": actions_taken,
            "summary": final_content[:500],
        }

    # ── Emergency override ────────────────────────────────────────

    async def run_emergency_override(
        self, trigger: str
    ) -> dict[str, Any]:
        """Immediate protective action — no waiting.

        Parses the trigger string to determine action:
          - "halt" or "circuit_breaker:*" → stop all trading
          - "kill <trader_id>" → kill the specific trader
          - Other → stop all as safety default

        Returns:
            Summary dict with type, trigger, and actions taken.
        """
        now = datetime.now(tz=timezone.utc)
        logger.warning("Emergency override triggered: %s", trigger)

        actions_taken: list[dict[str, Any]] = []
        trigger_lower = trigger.lower().strip()

        if trigger_lower.startswith("kill "):
            # Kill a specific trader
            trader_id = trigger[5:].strip()
            try:
                result = await self._pool.kill(
                    trader_id, reason=f"Emergency: {trigger}"
                )
                actions_taken.append(
                    {"action": "kill_trader", "trader_id": trader_id, "result": result}
                )
            except (KeyError, Exception) as exc:
                logger.error("Failed to kill trader %s: %s", trader_id, exc)
                actions_taken.append(
                    {"action": "kill_trader", "trader_id": trader_id, "error": str(exc)}
                )
        else:
            # Default: halt all trading (circuit breaker, "halt", or unknown)
            try:
                await self._pool.stop_all()
                actions_taken.append({"action": "halt_all", "trigger": trigger})
            except Exception as exc:
                logger.error("Failed to halt all traders: %s", exc)
                actions_taken.append(
                    {"action": "halt_all", "error": str(exc)}
                )

        # Log to DB
        await self._log_decision(
            decision_type="emergency_override",
            reasoning=f"Emergency override triggered by: {trigger}",
            action_taken=json.dumps(actions_taken),
            parameters=json.dumps({"trigger": trigger}),
        )

        # Emit SystemEvent
        director_report = DirectorReport(
            summary=f"EMERGENCY: {trigger}",
            actions=tuple(actions_taken),
            timestamp=now,
        )
        await self._emit_system_event(
            event_type="director_report",
            payload={
                "summary": director_report.summary,
                "emergency": True,
                "trigger": trigger,
            },
        )

        return {
            "type": "emergency_override",
            "timestamp": now.isoformat(),
            "trigger": trigger,
            "actions_taken": actions_taken,
        }

    # ── Main loop ─────────────────────────────────────────────────

    async def start(self) -> None:
        """Run the three-mode decision loop until stopped.

        Checks for emergencies every 10 seconds.
        Runs monitoring pulse every 15 minutes.
        Runs strategic review at ~4:30 PM ET.
        """
        logger.info("DirectorLoop starting")

        while not self._stopped:
            now = datetime.now(tz=timezone.utc)

            # Check for emergency triggers
            if self._emergency_trigger:
                await self.run_emergency_override(self._emergency_trigger)
                self._emergency_trigger = None

            # Check if time for strategic review (~4:30 PM ET)
            if self._is_strategic_review_time(now):
                await self.run_strategic_review()
                self._last_strategic_review = now

            # Regular monitoring pulse every 15 min
            if self._should_pulse(now):
                await self.run_monitoring_pulse()
                self._last_pulse = now

            await asyncio.sleep(_MAIN_LOOP_SLEEP)

        logger.info("DirectorLoop stopped")

    def stop(self) -> None:
        """Signal the main loop to stop."""
        self._stopped = True

    def trigger_emergency(self, reason: str) -> None:
        """Set an emergency trigger to be processed on next loop iteration."""
        self._emergency_trigger = reason

    # ── Private helpers ───────────────────────────────────────────

    def _should_pulse(self, now: datetime) -> bool:
        """Check if enough time has elapsed for a monitoring pulse."""
        if self._last_pulse is None:
            return True
        elapsed = (now - self._last_pulse).total_seconds()
        return elapsed >= MONITORING_PULSE_SECONDS

    def _is_strategic_review_time(self, now: datetime) -> bool:
        """Check if it's ~4:30 PM ET (approximate using UTC offset).

        Uses a simple UTC check: 4:30 PM ET is ~20:30 or 21:30 UTC
        depending on DST. We check both windows.
        """
        if self._last_strategic_review is not None:
            elapsed = (now - self._last_strategic_review).total_seconds()
            if elapsed < 23 * 3600:  # At most once per ~23 hours
                return False

        # 4:30 PM ET = 20:30 UTC (EDT) or 21:30 UTC (EST)
        hour = now.hour
        minute = now.minute
        return (
            (hour == 20 and minute >= 30) or
            (hour == 21 and minute >= 30) or
            (hour == 22 and minute < 30)
        )

    async def _call_llm_with_retry(
        self, user_message: str
    ) -> LLMResponse | None:
        """Call LLM with exponential backoff, up to MAX_LLM_RETRIES.

        Returns None if all attempts fail.
        """
        for attempt in range(1, MAX_LLM_RETRIES + 1):
            try:
                response = await self._llm.call(
                    system_prompt=DIRECTOR_SYSTEM_PROMPT,
                    user_message=user_message,
                    tools=DIRECTOR_TOOLS,
                )
                return response
            except Exception as exc:
                logger.error(
                    "LLM call attempt %d/%d failed: %s",
                    attempt,
                    MAX_LLM_RETRIES,
                    exc,
                )
                if attempt < MAX_LLM_RETRIES:
                    delay = _LLM_RETRY_BASE_DELAY * (2 ** (attempt - 1))
                    await asyncio.sleep(delay)

        logger.error("LLM unavailable after %d retries", MAX_LLM_RETRIES)
        return None

    async def _process_llm_conversation(
        self,
        initial_response: LLMResponse,
        user_message: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Process multi-turn LLM conversation with tool calls.

        Executes tool calls from LLM response, sends results back,
        continues until no more tool calls or max turns reached.

        Returns:
            (final_content_text, list_of_actions_taken)
        """
        response = initial_response
        actions_taken: list[dict[str, Any]] = []
        final_content = response.content
        max_turns = 5

        for _turn in range(max_turns):
            if not response.tool_calls:
                break

            # Execute each tool call
            tool_results: list[dict[str, Any]] = []
            for tool_call in response.tool_calls:
                tool_name = (
                    tool_call.get("name", "")
                    if isinstance(tool_call, dict)
                    else getattr(tool_call, "name", "")
                )
                tool_args_raw = (
                    tool_call.get("arguments", "{}")
                    if isinstance(tool_call, dict)
                    else getattr(tool_call, "arguments", "{}")
                )

                # Parse arguments
                if isinstance(tool_args_raw, str):
                    try:
                        tool_args = json.loads(tool_args_raw)
                    except json.JSONDecodeError:
                        tool_args = {}
                else:
                    tool_args = dict(tool_args_raw) if tool_args_raw else {}

                result_tuple = await execute_tool(
                    tool_name=tool_name,
                    tool_input=tool_args,
                    pool=self._pool,
                    capital_state=self._capital_state_getter(),
                    capital_manager_fn=self._capital_state_setter,
                    knowledge=self._knowledge,
                    db_store=self._db,
                    heat_zone=self._heat_zone_getter(),
                    breaker_state=self._breaker_state_getter(),
                    ws_manager=self._ws_manager,
                )
                result_dict = result_tuple[0] if isinstance(result_tuple, tuple) else result_tuple
                # If a new capital state was returned, apply it
                if isinstance(result_tuple, tuple) and result_tuple[1] is not None:
                    self._capital_state_setter(result_tuple[1])

                tool_results.append({
                    "tool": tool_name,
                    "args": tool_args,
                    "result": result_dict,
                })
                actions_taken.append({
                    "tool": tool_name,
                    "args": tool_args,
                    "status": result_dict.get("status", "unknown"),
                })

            # Send tool results back to LLM for continuation
            continuation_message = (
                f"{user_message}\n\n## Tool Results\n"
                + json.dumps(tool_results, default=str)
            )

            try:
                response = await self._llm.call(
                    system_prompt=DIRECTOR_SYSTEM_PROMPT,
                    user_message=continuation_message,
                    tools=DIRECTOR_TOOLS,
                )
                final_content = response.content
            except Exception as exc:
                logger.error("LLM continuation call failed: %s", exc)
                break

        return final_content, actions_taken

    def _get_massive_data(self) -> dict | None:
        """Read technical indicators from MassiveClient if available."""
        if self._massive_client is None:
            return None

        try:
            # Get indicators for active tickers from pool
            traders = self._pool.list_traders(
                status_filter="active"
            )
            tickers = {t.get("ticker", "") for t in traders if t.get("ticker")}

            if not tickers:
                return None

            data: dict[str, dict] = {}
            for ticker in tickers:
                indicators = self._massive_client.get_technical_indicators(
                    ticker
                )
                if indicators:
                    data[ticker] = indicators

            return data if data else None
        except Exception as exc:
            logger.warning("Failed to get Massive data: %s", exc)
            return None

    def _get_market_conditions(self) -> dict:
        """Assemble market conditions dict from available sources."""
        conditions: dict[str, Any] = {}

        # Get active tickers from pool
        try:
            traders = self._pool.list_traders(
                status_filter="active"
            )
            conditions["active_tickers"] = [
                t.get("ticker", "") for t in traders if t.get("ticker")
            ]
        except Exception:
            conditions["active_tickers"] = []

        return conditions

    def _get_relevant_memories(self) -> list[str]:
        """Search knowledge graph for relevant memories."""
        try:
            results = self._knowledge.search("trading strategy performance")
            return [r.get("snippet", "") for r in results if r.get("snippet")]
        except Exception as exc:
            logger.warning("Failed to search knowledge graph: %s", exc)
            return []

    async def _get_day_performance(self) -> list[dict]:
        """Query DB for today's performance data."""
        try:
            history = await self._db.get_portfolio_history(limit=10)
            return history
        except Exception as exc:
            logger.warning("Failed to get day performance: %s", exc)
            return []

    def _extract_and_store_insights(self, llm_content: str) -> None:
        """Extract actionable insights from LLM response and store in knowledge graph.

        Looks for lines prefixed with "INSIGHT:" or "LESSON:" in the LLM output.
        """
        if not llm_content:
            return

        for line in llm_content.splitlines():
            stripped = line.strip()
            if stripped.startswith("INSIGHT:") or stripped.startswith("LESSON:"):
                insight = stripped.split(":", 1)[1].strip()
                if insight:
                    try:
                        timestamp = datetime.now(tz=timezone.utc).strftime(
                            "%Y%m%d_%H%M%S"
                        )
                        path = f"insights/auto_{timestamp}.md"
                        self._knowledge.write_node(path, f"# Auto Insight\n\n{insight}\n")
                        logger.info("Stored insight: %s", insight[:80])
                    except Exception as exc:
                        logger.warning("Failed to store insight: %s", exc)

    async def _log_decision(
        self,
        *,
        decision_type: str,
        reasoning: str,
        action_taken: str,
        parameters: str | None = None,
    ) -> None:
        """Log a director decision to the database."""
        now = datetime.now(tz=timezone.utc)
        try:
            await self._db.insert_director_decision(
                decision_type=decision_type,
                reasoning=reasoning,
                action_taken=action_taken,
                parameters=parameters,
                outcome=None,
                timestamp=now.isoformat(),
            )
        except Exception as exc:
            logger.error("Failed to log decision: %s", exc)

    async def _emit_system_event(
        self,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        """Emit a SystemEvent to the TUI via the system_event_queue."""
        event = SystemEvent(
            event_type=event_type,
            payload=payload,
            timestamp=datetime.now(tz=timezone.utc),
        )
        try:
            self._system_event_queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("System event queue full, dropping event: %s", event_type)


# ── Module-level helpers ──────────────────────────────────────────


def _handle_directive_shortcut(directive: HumanDirective) -> str:
    """Handle simple Board directives without LLM call.

    Returns an acknowledgement string.
    """
    text = directive.text.strip().lower()

    if text in ("halt", "stop", "pause all"):
        return f"Acknowledged: {directive.text}"

    return f"Received directive: {directive.text}"


def _deployment_pct(capital: CapitalState) -> float:
    """Compute deployment percentage from capital state."""
    if capital.total_equity <= 0:
        return 0.0
    total_deployed = sum(capital.deployed.values()) if capital.deployed else 0.0
    return total_deployed / capital.total_equity


def _reserve_pct(capital: CapitalState) -> float:
    """Compute reserve percentage from capital state."""
    if capital.total_equity <= 0:
        return 0.0
    return capital.reserve / capital.total_equity
