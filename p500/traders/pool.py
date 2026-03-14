"""TraderPool: lifecycle manager for trader Tasks.

Manages spawning, killing, adjusting, pausing, and resuming trader
asyncio.Tasks on Director command. Enforces the MAX_CONCURRENT_TRADERS cap.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable

from p500.messages import DirectorCommand
from p500.risk.constants import MAX_CONCURRENT_TRADERS
from p500.traders.config import TraderConfig, validate_config, with_changes
from p500.traders.runner import TraderRunner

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

logger = logging.getLogger(__name__)


def _active_count(registry: dict[str, dict]) -> int:
    """Count traders with status 'active'."""
    return sum(1 for entry in registry.values() if entry["status"] == "active")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TraderPool:
    """Manages the lifecycle of all trader asyncio.Tasks.

    The registry is a mutable dict (state manager by design), but every
    TraderConfig stored inside is an immutable frozen dataclass.
    """

    def __init__(
        self,
        synth_client: SynthWSClient,
        polymarket_client: PolymarketWSClient,
        massive_client: MassiveClient | None,
        uw_client: UWClient,
        paper_engine: PaperTradingEngine,
        capital_state_getter: Callable[[], CapitalState],
        heat_zone_getter: Callable[[], HeatZone],
        report_queue: asyncio.Queue,
        system_event_queue: asyncio.Queue,
        db_store: DatabaseStore | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self._synth_client = synth_client
        self._polymarket_client = polymarket_client
        self._massive_client = massive_client
        self._uw_client = uw_client
        self._paper_engine = paper_engine
        self._capital_state_getter = capital_state_getter
        self._heat_zone_getter = heat_zone_getter
        self._report_queue = report_queue
        self._system_event_queue = system_event_queue
        self._db_store = db_store
        self._llm_client = llm_client

        # Mutable registry -- keyed by trader_id
        self._registry: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Spawn
    # ------------------------------------------------------------------

    async def spawn(self, config: TraderConfig) -> str:
        """Create and start a new trader Task.

        Validates the config, enforces the concurrent trader cap, creates
        a TraderRunner, wraps it in an asyncio.Task, and registers it.

        Returns the trader_id.

        Raises:
            ValueError: If the config is invalid.
            RuntimeError: If at MAX_CONCURRENT_TRADERS or trader_id exists.
        """
        validate_config(config)

        if config.trader_id in self._registry:
            msg = f"Trader '{config.trader_id}' already exists in registry"
            raise RuntimeError(msg)

        if _active_count(self._registry) >= MAX_CONCURRENT_TRADERS:
            msg = (
                f"Cannot spawn trader '{config.trader_id}': "
                f"at MAX_CONCURRENT_TRADERS cap ({MAX_CONCURRENT_TRADERS})"
            )
            raise RuntimeError(msg)

        command_queue: asyncio.Queue[DirectorCommand] = asyncio.Queue()

        runner = TraderRunner(
            config=config,
            synth_client=self._synth_client,
            polymarket_client=self._polymarket_client,
            massive_client=self._massive_client,  # type: ignore[arg-type]
            uw_client=self._uw_client,
            paper_engine=self._paper_engine,
            capital_state_getter=self._capital_state_getter,
            heat_zone_getter=self._heat_zone_getter,
            report_queue=self._report_queue,
            command_queue=command_queue,
            system_event_queue=self._system_event_queue,
            db_store=self._db_store,
            llm_client=self._llm_client,
        )

        task = asyncio.create_task(
            runner.start(),
            name=f"trader-{config.trader_id}",
        )

        self._registry[config.trader_id] = {
            "trader_id": config.trader_id,
            "task": task,
            "runner": runner,
            "config": config,
            "status": "active",
            "command_queue": command_queue,
        }

        logger.info("Spawned trader %s (%s/%s)", config.trader_id, config.ticker, config.contract_type)
        return config.trader_id

    # ------------------------------------------------------------------
    # Kill
    # ------------------------------------------------------------------

    async def kill(self, trader_id: str, reason: str = "") -> dict:
        """Stop a trader and mark it killed.

        Calls runner.stop(), cancels the asyncio.Task, and updates the
        registry status.

        Returns a summary dict.

        Raises:
            KeyError: If trader_id is not found.
        """
        entry = self._get_entry_or_raise(trader_id)

        runner: TraderRunner = entry["runner"]
        task: asyncio.Task = entry["task"]

        try:
            await runner.stop()
        except Exception:
            logger.warning("Error stopping runner for %s", trader_id, exc_info=True)

        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

        entry["status"] = "killed"

        logger.info("Killed trader %s: %s", trader_id, reason)
        return {
            "trader_id": trader_id,
            "reason": reason,
            "final_status": "killed",
        }

    # ------------------------------------------------------------------
    # Adjust
    # ------------------------------------------------------------------

    async def adjust(self, trader_id: str, **changes: object) -> TraderConfig:
        """Apply immutable config changes to a trader.

        Uses with_changes() for an immutable update, validates the new
        config, sends an 'adjust' command via the command queue, and
        updates the registry.

        Returns the new config.

        Raises:
            KeyError: If trader_id is not found.
            ValueError: If the resulting config is invalid.
        """
        entry = self._get_entry_or_raise(trader_id)
        old_config: TraderConfig = entry["config"]

        new_config = with_changes(old_config, **changes)
        validate_config(new_config)

        command = DirectorCommand(
            command="adjust",
            payload={"config": new_config},
            timestamp=_now(),
        )
        command_queue: asyncio.Queue = entry["command_queue"]
        await command_queue.put(command)

        entry["config"] = new_config

        logger.info("Adjusted trader %s: %s", trader_id, changes)
        return new_config

    # ------------------------------------------------------------------
    # Pause / Resume
    # ------------------------------------------------------------------

    async def pause(self, trader_id: str) -> None:
        """Send a pause command to the trader's command queue.

        Raises:
            KeyError: If trader_id is not found.
        """
        entry = self._get_entry_or_raise(trader_id)
        command = DirectorCommand(
            command="pause",
            payload={},
            timestamp=_now(),
        )
        await entry["command_queue"].put(command)
        logger.info("Paused trader %s", trader_id)

    async def resume(self, trader_id: str) -> None:
        """Send a resume command to the trader's command queue.

        Raises:
            KeyError: If trader_id is not found.
        """
        entry = self._get_entry_or_raise(trader_id)
        command = DirectorCommand(
            command="resume",
            payload={},
            timestamp=_now(),
        )
        await entry["command_queue"].put(command)
        logger.info("Resumed trader %s", trader_id)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def list_traders(self, status_filter: str = "all") -> list[dict]:
        """Return a list of trader info dicts, optionally filtered by status.

        Each dict contains: trader_id, ticker, contract_type, status, config.
        """
        results: list[dict] = []
        for entry in self._registry.values():
            if status_filter != "all" and entry["status"] != status_filter:
                continue
            results.append({
                "trader_id": entry["trader_id"],
                "ticker": entry["config"].ticker,
                "contract_type": entry["config"].contract_type,
                "status": entry["status"],
                "config": entry["config"],
            })
        return results

    def get_trader(self, trader_id: str) -> dict | None:
        """Return trader info dict or None if not found."""
        entry = self._registry.get(trader_id)
        if entry is None:
            return None
        return {
            "trader_id": entry["trader_id"],
            "ticker": entry["config"].ticker,
            "contract_type": entry["config"].contract_type,
            "status": entry["status"],
            "config": entry["config"],
            "task": entry["task"],
            "command_queue": entry["command_queue"],
        }

    # ------------------------------------------------------------------
    # Stop all
    # ------------------------------------------------------------------

    async def stop_all(self) -> None:
        """Kill all active traders gracefully."""
        active_ids = [
            tid for tid, entry in self._registry.items()
            if entry["status"] == "active"
        ]
        for trader_id in active_ids:
            try:
                await self.kill(trader_id, reason="pool shutdown")
            except Exception:
                logger.warning("Error killing trader %s during shutdown", trader_id, exc_info=True)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _get_entry_or_raise(self, trader_id: str) -> dict:
        """Retrieve a registry entry or raise KeyError."""
        entry = self._registry.get(trader_id)
        if entry is None:
            msg = f"Trader '{trader_id}' not found in registry"
            raise KeyError(msg)
        return entry
