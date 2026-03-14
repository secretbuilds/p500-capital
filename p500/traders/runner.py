"""TraderRunner: 5-min async cycle per trader.

Each trader runs an independent async loop that:
1. Checks pause/command state
2. Verifies entry window
3. Fetches cached data from WS clients
4. Evaluates the Synth Edge strategy
5. Submits orders via PaperTradingEngine
6. Reports results to Director via queues

NEVER crashes the loop. All exceptions are caught, logged, and reported.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from p500.messages import DirectorCommand, SystemEvent, TraderReport
from p500.traders.strategies.synth_edge import TradeDecision, evaluate

if TYPE_CHECKING:
    from p500.capital.state import CapitalState
    from p500.data.massive_client import MassiveClient
    from p500.data.polymarket_ws import PolymarketWSClient
    from p500.data.synth_ws import SynthWSClient
    from p500.data.uw_client import UWClient
    from p500.db.store import DatabaseStore
    from p500.execution.paper import PaperTradingEngine
    from p500.llm.client import LLMClient
    from p500.risk.heat import HeatZone
    from p500.traders.config import TraderConfig

logger = logging.getLogger(__name__)

CYCLE_INTERVAL_SECONDS: float = 300.0  # 5 minutes


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _current_time_str() -> str:
    """Return current UTC time as HH:MM string."""
    return datetime.now(tz=timezone.utc).strftime("%H:%M")


def _is_within_entry_window(
    current_time: str,
    window_start: str,
    window_end: str,
) -> bool:
    """Check whether current_time (HH:MM) falls within the entry window.

    Handles same-day windows only (start <= end).
    """
    return window_start <= current_time <= window_end


def _now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(tz=timezone.utc)


def _build_heartbeat_report(trader_id: str, reason: str) -> TraderReport:
    """Build a heartbeat TraderReport."""
    return TraderReport(
        trader_id=trader_id,
        report_type="heartbeat",
        details={"reason": reason},
        timestamp=_now(),
    )


def _build_skip_report(trader_id: str, reason: str) -> TraderReport:
    """Build a trade_skipped TraderReport."""
    return TraderReport(
        trader_id=trader_id,
        report_type="trade_skipped",
        details={"reason": reason},
        timestamp=_now(),
    )


def _build_executed_report(
    trader_id: str,
    decision_details: dict,
) -> TraderReport:
    """Build a trade_executed TraderReport."""
    return TraderReport(
        trader_id=trader_id,
        report_type="trade_executed",
        details=decision_details,
        timestamp=_now(),
    )


def _build_system_event(
    trader_id: str,
    event_type: str,
    payload: Mapping[str, Any],
) -> SystemEvent:
    """Build a SystemEvent for the TUI."""
    return SystemEvent(
        event_type=event_type,
        payload={**payload, "trader_id": trader_id},
        timestamp=_now(),
    )


def _extract_lp_probability(lp_probs_raw: dict | None) -> float:
    """Extract a float probability from LP probs data.

    Falls back to 0.5 if data is missing or unparseable.
    """
    if lp_probs_raw is None:
        return 0.5

    prob = lp_probs_raw.get("probability")
    if prob is not None:
        try:
            return float(prob)
        except (ValueError, TypeError):
            pass

    return 0.5


# ---------------------------------------------------------------------------
# TraderRunner
# ---------------------------------------------------------------------------


class TraderRunner:
    """Async run loop for a single trader.

    Managed as an asyncio.Task by TraderPool. Fetches data, evaluates
    strategy, submits orders, and reports results every 5 minutes.
    """

    def __init__(
        self,
        config: TraderConfig,
        synth_client: SynthWSClient,
        polymarket_client: PolymarketWSClient,
        massive_client: MassiveClient,
        uw_client: UWClient,
        paper_engine: PaperTradingEngine,
        capital_state_getter: Callable[[], CapitalState],
        heat_zone_getter: Callable[[], HeatZone],
        report_queue: asyncio.Queue,
        command_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
        db_store: DatabaseStore | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self._config = config
        self._synth_client = synth_client
        self._polymarket_client = polymarket_client
        self._massive_client = massive_client
        self._uw_client = uw_client
        self._paper_engine = paper_engine
        self._capital_state_getter = capital_state_getter
        self._heat_zone_getter = heat_zone_getter
        self._report_queue = report_queue
        self._command_queue = command_queue
        self._system_event_queue = system_event_queue
        self._db_store = db_store
        self._llm_client = llm_client

        self._paused: bool = config.paused
        self._stopped: bool = False

    # -- Public properties --------------------------------------------------

    @property
    def trader_id(self) -> str:
        """Return the trader's unique identifier."""
        return self._config.trader_id

    @property
    def paused(self) -> bool:
        """Whether the trader is currently paused."""
        return self._paused

    @property
    def stopped(self) -> bool:
        """Whether the trader has been stopped."""
        return self._stopped

    # -- Lifecycle ----------------------------------------------------------

    async def start(self) -> None:
        """Run the 5-min cycle loop until stopped.

        This is the entry point for the asyncio.Task. It runs cycles
        with CYCLE_INTERVAL_SECONDS between them.
        """
        logger.info("Trader %s starting run loop", self.trader_id)

        while not self._stopped:
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                logger.info("Trader %s loop cancelled", self.trader_id)
                break
            except Exception:
                # Defensive: should never reach here since run_cycle
                # catches everything, but belt-and-suspenders.
                logger.exception(
                    "Trader %s unexpected error in start loop", self.trader_id
                )

            if not self._stopped and CYCLE_INTERVAL_SECONDS > 0:
                try:
                    await asyncio.sleep(CYCLE_INTERVAL_SECONDS)
                except asyncio.CancelledError:
                    break

        logger.info("Trader %s run loop exited", self.trader_id)

    async def stop(self) -> None:
        """Set stop flag. Current cycle completes, then loop exits."""
        self._stopped = True
        logger.info("Trader %s stop requested", self.trader_id)

    # -- Core cycle ---------------------------------------------------------

    async def run_cycle(self) -> TraderReport:
        """Execute one 5-minute cycle iteration.

        Steps:
        1. Process pending commands
        2. Check pause state
        3. Check entry window
        4. Fetch data
        5. Evaluate strategy
        6. Submit order if appropriate
        7. Report results

        Never raises -- all exceptions become error/skip reports.
        """
        try:
            return await self._run_cycle_inner()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception(
                "Trader %s cycle error: %s", self.trader_id, exc
            )
            report = _build_skip_report(
                self.trader_id,
                f"Cycle error: {exc}",
            )
            await self._emit(report)
            return report

    async def _run_cycle_inner(self) -> TraderReport:
        """Inner cycle logic, may raise on unexpected errors."""
        # Step 1: Process pending commands (non-blocking)
        self._drain_commands()

        # Step 2: Check if paused
        if self._paused:
            report = _build_heartbeat_report(self.trader_id, "paused")
            await self._emit(report)
            return report

        # Step 3: Check entry window
        current_time = _current_time_str()
        if not _is_within_entry_window(
            current_time,
            self._config.entry_window_start,
            self._config.entry_window_end,
        ):
            report = _build_heartbeat_report(
                self.trader_id,
                f"Outside entry window ({self._config.entry_window_start}"
                f"-{self._config.entry_window_end}), current={current_time}",
            )
            await self._emit(report)
            return report

        # Step 4: Fetch data from WS client caches
        data = await self._fetch_data()

        # Step 5: Validate critical data
        if data["percentiles"] is None:
            report = _build_skip_report(
                self.trader_id,
                "Missing critical data: percentiles unavailable",
            )
            await self._emit(report)
            return report

        if data["market_price"] is None:
            report = _build_skip_report(
                self.trader_id,
                "Missing critical data: market_price unavailable",
            )
            await self._emit(report)
            return report

        # Step 6: Evaluate strategy
        try:
            decision = self._evaluate_strategy(data)
        except Exception as exc:
            logger.warning(
                "Trader %s strategy error: %s", self.trader_id, exc
            )
            report = _build_skip_report(
                self.trader_id,
                f"Strategy error: {exc}",
            )
            await self._emit(report)
            return report

        # Step 7: Submit order or report skip
        if decision.should_trade:
            report = await self._submit_trade(decision, data["market_price"])
        else:
            gate_failures = [
                g for g in decision.gate_results if not g.get("passed", True)
            ]
            report = _build_skip_report(
                self.trader_id,
                f"Gates failed: {gate_failures}",
            )

        await self._emit(report)
        return report

    # -- Data fetching ------------------------------------------------------

    async def _fetch_data(self) -> dict:
        """Fetch all data sources. Returns dict with nullable values.

        Non-blocking reads from WS client caches, plus one async call
        for UW sentiment.
        """
        ticker = self._config.ticker
        contract_type = self._config.contract_type

        # Synth data (synchronous cache reads)
        percentiles = self._synth_client.get_percentiles(ticker)
        lp_probs_raw = self._synth_client.get_lp_probs(ticker)
        up_down = self._synth_client.get_up_down(ticker)

        # Polymarket price (synchronous cache read)
        market_price = self._polymarket_client.get_price_for_ticker(
            ticker, contract_type
        )

        # Massive indicators (synchronous)
        indicators = self._massive_client.get_technical_indicators(ticker)
        vix = indicators.get("rsi_14") if indicators else None
        if vix is None:
            vix = 20.0

        # Premarket gap
        premarket_signal = self._massive_client.get_premarket_signal(ticker)
        premarket_gap_pct = (
            premarket_signal.gap_pct if premarket_signal is not None else None
        )

        # UW sentiment (async)
        try:
            uw_signal = await self._uw_client.get_flow_sentiment(ticker)
        except Exception:
            logger.warning(
                "Trader %s UW fetch failed, using neutral", self.trader_id
            )
            uw_signal = "neutral"

        return {
            "percentiles": percentiles,
            "lp_probs": _extract_lp_probability(lp_probs_raw),
            "up_down": up_down if up_down is not None else 0.5,
            "market_price": market_price,
            "vix": vix,
            "uw_signal": uw_signal,
            "premarket_gap_pct": premarket_gap_pct,
        }

    # -- Strategy evaluation ------------------------------------------------

    def _evaluate_strategy(self, data: dict) -> TradeDecision:
        """Call the Synth Edge evaluate function with collected data.

        Pure function call -- no side effects.
        """
        capital_state = self._capital_state_getter()
        heat_zone = self._heat_zone_getter()

        synth_data = {
            "percentiles": data["percentiles"],
            "up_down": data["up_down"],
            "lp_probs": data["lp_probs"],
        }

        return evaluate(
            config=self._config,
            synth_data=synth_data,
            market_price=data["market_price"],
            vix=data["vix"],
            event_shrinkage=1.0,
            uw_signal=data["uw_signal"],
            existing_positions={},
            capital_state=capital_state,
            heat_zone=heat_zone,
            n_historical_trades=0,
            premarket_gap_pct=data["premarket_gap_pct"],
        )

    # -- Order submission ---------------------------------------------------

    async def _submit_trade(
        self,
        decision: TradeDecision,
        market_price: float,
    ) -> TraderReport:
        """Submit an order to the paper trading engine and build report."""
        try:
            order = await self._paper_engine.submit_order(
                ticker=self._config.ticker,
                contract_type=self._config.contract_type,
                side=decision.side,
                price=market_price,
                size=decision.position_size,
                trader_id=self.trader_id,
            )
            return _build_executed_report(
                self.trader_id,
                {
                    "order_id": order.order_id,
                    "side": decision.side,
                    "price": market_price,
                    "size": decision.position_size,
                    "edge": decision.edge,
                    "tier": decision.tier,
                    "p_ensemble": decision.p_ensemble,
                    "p_combined": decision.p_combined,
                },
            )
        except Exception as exc:
            logger.warning(
                "Trader %s order submission failed: %s", self.trader_id, exc
            )
            return _build_skip_report(
                self.trader_id,
                f"Order submission failed: {exc}",
            )

    # -- Command processing -------------------------------------------------

    def _drain_commands(self) -> None:
        """Process all pending commands from the command queue (non-blocking)."""
        while True:
            try:
                cmd: DirectorCommand = self._command_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._process_command(cmd)

    def _process_command(self, cmd: DirectorCommand) -> None:
        """Handle a single DirectorCommand."""
        logger.info(
            "Trader %s received command: %s", self.trader_id, cmd.command
        )

        if cmd.command == "pause":
            self._paused = True

        elif cmd.command == "resume":
            self._paused = False

        elif cmd.command == "kill":
            self._stopped = True

        elif cmd.command == "adjust":
            # Future: adjust config parameters
            logger.info(
                "Trader %s adjust command received (not yet implemented)",
                self.trader_id,
            )

        else:
            logger.warning(
                "Trader %s unknown command: %s", self.trader_id, cmd.command
            )

    # -- Queue emission -----------------------------------------------------

    async def _emit(self, report: TraderReport) -> None:
        """Send report to both the Director report queue and TUI event queue."""
        await self._report_queue.put(report)

        event = _build_system_event(
            self.trader_id,
            f"trader_{report.report_type}",
            report.details,
        )
        await self._system_event_queue.put(event)
