"""Bootstrap: wire dependencies, start event loop."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import webbrowser
from datetime import datetime
from typing import Any

from p500.capital.manager import create_initial
from p500.capital.state import CapitalState
from p500.config import AppConfig
from p500.context import AppContext
from p500.data.polymarket_ws import PolymarketWSClient
from p500.data.synth_ws import SynthWSClient
from p500.data.uw_client import UWClient
from p500.data.ws_manager import WSManager
from p500.db.store import DatabaseStore
from p500.director.context import build_context
from p500.director.loop import DirectorLoop
from p500.execution.paper import PaperTradingEngine
from p500.llm.client import LLMClient
from p500.memory.skill_graph import SkillGraph
from p500.messages import SystemEvent
from p500.risk.circuit_breakers import CircuitBreakerState
from p500.risk.heat import HeatZone, compute_drawdown, compute_heat_zone
from p500.traders.pool import TraderPool
from p500.web.events import EventBus

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Secret redaction filter
# ---------------------------------------------------------------------------

_SECRET_PATTERN = re.compile(
    r"(?:api[_-]?key|token|secret|password|passphrase|authorization)"
    r"[\s:=]+(?:Bearer\s+)?['\"]?([A-Za-z0-9_\-]{8,})",
    re.IGNORECASE,
)


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts strings matching common API key patterns."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_PATTERN.sub(
                lambda m: m.group(0).replace(m.group(1), "***REDACTED***"),
                record.msg,
            )
        # Also redact string args (Python logging uses lazy formatting:
        # logger.info("key=%s", secret) — the secret lives in record.args)
        if record.args is not None:
            if isinstance(record.args, dict):
                record.args = {
                    k: (
                        _SECRET_PATTERN.sub(
                            lambda m: m.group(0).replace(
                                m.group(1), "***REDACTED***"
                            ),
                            v,
                        )
                        if isinstance(v, str)
                        else v
                    )
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    _SECRET_PATTERN.sub(
                        lambda m: m.group(0).replace(
                            m.group(1), "***REDACTED***"
                        ),
                        arg,
                    )
                    if isinstance(arg, str)
                    else arg
                    for arg in record.args
                )
        return True


# ---------------------------------------------------------------------------
# StateHolder — mutable wrapper for immutable state objects
# ---------------------------------------------------------------------------


class StateHolder[T]:
    """Thread-safe mutable wrapper around an immutable value.

    Provides get/set methods so closures and callbacks can share
    a reference to the *holder* while the inner value is replaced
    atomically with a new immutable instance.
    """

    __slots__ = ("_value",)

    def __init__(self, initial: T) -> None:
        self._value = initial

    def get(self) -> T:
        """Return the current immutable value."""
        return self._value

    def set(self, new_value: T) -> None:  # noqa: A003
        """Replace the current value with a new immutable instance."""
        self._value = new_value


# ---------------------------------------------------------------------------
# NullWSClient — stand-in when a real WS client is unavailable
# ---------------------------------------------------------------------------


class NullWSClient:
    """No-op WebSocket client satisfying WSClientProtocol.

    Used when an optional data source (e.g. Polygon / Massive) has
    no API key configured.
    """

    last_update_time: datetime | None = None

    async def connect(self) -> None:
        """Block forever (manager will never actually call this)."""
        await asyncio.Event().wait()

    async def disconnect(self) -> None:
        """No-op."""

    def is_connected(self) -> bool:
        """Always disconnected."""
        return False


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------


def _configure_logging(level: str) -> None:
    """Configure root logger to write to a log file (not stderr).

    Textual owns the terminal — any stderr output corrupts the TUI.
    All logs go to data/p500.log instead.
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    log_dir = os.path.join("data")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "p500.log")

    handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    handler.setLevel(numeric_level)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    handler.addFilter(SecretRedactionFilter())

    root = logging.getLogger()
    root.setLevel(numeric_level)
    root.addHandler(handler)


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------


def _validate_config(config: AppConfig) -> bool:
    """Validate required and optional secrets. Returns True if runnable."""
    if not config.synth_api_key:
        logger.error(
            "SYNTH_API_KEY is required but not set. "
            "Export it or add it to .env"
        )
        return False

    if not config.polygon_api_key:
        logger.warning(
            "POLYGON_API_KEY not set — Massive.com data will be unavailable"
        )
    if not config.uw_api_key:
        logger.warning(
            "UW_API_KEY not set — Unusual Whales sentiment will default to neutral"
        )
    if not config.poly_api_key:
        logger.warning(
            "POLY_API_KEY not set — Polymarket live trading disabled"
        )

    return True


# ---------------------------------------------------------------------------
# Capital state loading
# ---------------------------------------------------------------------------


async def _load_or_create_capital(
    db_store: DatabaseStore,
    paper_bankroll: float,
) -> CapitalState:
    """Try to reconcile capital from DB; create fresh if no ledger entries."""
    ledger = await db_store.get_capital_ledger()
    if ledger:
        _consistent, computed, _recorded = await db_store.reconcile_balance()
        logger.info(
            "Reconciled capital from DB: balance=$%.2f (%d ledger entries)",
            computed,
            len(ledger),
        )
        return CapitalState(
            total_equity=computed,
            reserve=computed,
            peak_equity=computed,
            starting_capital=computed,
        )

    logger.info(
        "No existing ledger — creating fresh capital state: $%.2f",
        paper_bankroll,
    )
    return create_initial(paper_bankroll)


# ---------------------------------------------------------------------------
# System event consumer
# ---------------------------------------------------------------------------


async def _consume_system_events(
    queue: asyncio.Queue[SystemEvent],
    app: Any,
) -> None:
    """Read SystemEvents from queue and post Textual messages to the app.

    Runs until cancelled.
    """
    while True:
        event = await queue.get()
        try:
            app.post_message(event)
        except Exception:
            logger.debug(
                "Failed to post system event %s to TUI",
                event.event_type,
                exc_info=True,
            )


# ---------------------------------------------------------------------------
# Web server port
# ---------------------------------------------------------------------------

_WEB_PORT = 8420


# ---------------------------------------------------------------------------
# run() — main async orchestration
# ---------------------------------------------------------------------------


async def run(*, tui: bool = False) -> None:
    """Wire all components and start the application.

    Args:
        tui: If True, launch the Textual TUI. Otherwise start the
             FastAPI web dashboard (default).
    """

    # 1. Load config
    config = AppConfig()
    _configure_logging(config.log_level)
    logger.info("P500 Capital starting up...")

    # 2. Validate secrets
    if not _validate_config(config):
        logger.error("Configuration validation failed — aborting")
        return

    # 3. Initialize SQLite
    os.makedirs(os.path.dirname(config.db_path) or ".", exist_ok=True)
    db_store = DatabaseStore(config.db_path)
    await db_store.init_db()

    # 4. Load or create CapitalState
    capital_state = await _load_or_create_capital(
        db_store, config.paper_bankroll
    )

    # 5. Create asyncio Queues
    report_queue: asyncio.Queue = asyncio.Queue()
    directive_queue: asyncio.Queue = asyncio.Queue()
    system_event_queue: asyncio.Queue = asyncio.Queue()

    # 6. Create data clients
    synth_client = SynthWSClient(config.synth_api_key)
    polymarket_client = PolymarketWSClient()
    uw_client = UWClient(config.uw_api_key or None)

    massive_client = None
    if config.polygon_api_key:
        from p500.data.massive_client import MassiveClient

        massive_client = MassiveClient(config.polygon_api_key)

    # 7. Create WSManager
    # MassiveClient doesn't implement WSClientProtocol (uses start_ws/stop_ws
    # instead of connect/disconnect), so WSManager always gets a NullWSClient
    # for the massive slot. MassiveClient is started separately.
    ws_manager = WSManager(
        synth_client,  # type: ignore[arg-type]  # read-only property satisfies Protocol attribute
        polymarket_client,  # type: ignore[arg-type]  # read-only property satisfies Protocol attribute
        NullWSClient(),
    )

    # 8. Create components
    knowledge = SkillGraph("knowledge")
    paper_engine = PaperTradingEngine(db_store)
    llm_client = LLMClient()

    # 9. Create mutable state holders
    capital_holder: StateHolder[CapitalState] = StateHolder(capital_state)

    initial_drawdown = compute_drawdown(
        capital_state.total_equity, capital_state.peak_equity
    )
    heat_holder: StateHolder[HeatZone] = StateHolder(
        compute_heat_zone(initial_drawdown)
    )

    breaker_holder: StateHolder[CircuitBreakerState] = StateHolder(
        CircuitBreakerState()
    )

    # 10. Create TraderPool
    trader_pool = TraderPool(
        synth_client=synth_client,
        polymarket_client=polymarket_client,
        massive_client=massive_client,
        uw_client=uw_client,
        paper_engine=paper_engine,
        capital_state_getter=capital_holder.get,
        heat_zone_getter=heat_holder.get,
        report_queue=report_queue,
        system_event_queue=system_event_queue,
        db_store=db_store,
        llm_client=llm_client,
    )

    # 11. Create DirectorLoop
    director = DirectorLoop(
        llm_client=llm_client,
        pool=trader_pool,
        capital_state_getter=capital_holder.get,
        capital_state_setter=capital_holder.set,
        heat_zone_getter=heat_holder.get,
        breaker_state_getter=breaker_holder.get,
        breaker_state_setter=breaker_holder.set,
        knowledge=knowledge,
        db_store=db_store,
        context_builder=build_context,
        report_queue=report_queue,
        directive_queue=directive_queue,
        system_event_queue=system_event_queue,
        ws_manager=ws_manager,
        massive_client=massive_client,
    )

    # 12. Build AppContext (shared dependency container)
    ctx = AppContext(
        config=config,
        db_store=db_store,
        capital_holder=capital_holder,
        heat_holder=heat_holder,
        breaker_holder=breaker_holder,
        trader_pool=trader_pool,
        director=director,
        paper_engine=paper_engine,
        synth_client=synth_client,
        polymarket_client=polymarket_client,
        ws_manager=ws_manager,
        directive_queue=directive_queue,
        system_event_queue=system_event_queue,
    )

    # 13. Create EventBus for SSE streaming
    event_bus = EventBus()

    # 14. Setup background tasks
    background_tasks: list[asyncio.Task] = []

    async def _start_background_services() -> None:
        """Launch WS connections, Director loop, and event forwarding."""
        ws_task = asyncio.create_task(
            ws_manager.start(), name="ws-manager-start"
        )
        background_tasks.append(ws_task)

        director_task = asyncio.create_task(
            director.start(), name="director-loop"
        )
        background_tasks.append(director_task)

        # If massive_client exists, start it separately (not via WSManager)
        if massive_client is not None:
            massive_task = asyncio.create_task(
                massive_client.start_ws([]),
                name="massive-ws",
            )
            background_tasks.append(massive_task)

        logger.info("All background services started")

    async def _shutdown(close_massive: bool = True) -> None:
        """Shutdown in reverse order."""
        logger.info("Shutting down P500 Capital...")

        director.stop()

        for task in background_tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(*background_tasks, return_exceptions=True)

        await trader_pool.stop_all()
        await ws_manager.stop()

        if close_massive and massive_client is not None:
            await massive_client.stop_ws()

        await db_store.close()
        logger.info("P500 Capital shutdown complete")

    # 15. Run in selected mode
    if tui:
        await _run_tui(
            ctx=ctx,
            system_event_queue=system_event_queue,
            directive_queue=directive_queue,
            start_services=_start_background_services,
            shutdown=_shutdown,
            background_tasks=background_tasks,
        )
    else:
        await _run_web(
            ctx=ctx,
            event_bus=event_bus,
            system_event_queue=system_event_queue,
            start_services=_start_background_services,
            shutdown=_shutdown,
        )


# ---------------------------------------------------------------------------
# TUI mode
# ---------------------------------------------------------------------------


async def _run_tui(
    *,
    ctx: AppContext,
    system_event_queue: asyncio.Queue,
    directive_queue: asyncio.Queue,
    start_services: Any,
    shutdown: Any,
    background_tasks: list[asyncio.Task],
) -> None:
    """Run the Textual TUI as the main blocking interface."""
    from p500.tui.app import P500App

    app = P500App(directive_queue=directive_queue)

    async def _start_with_tui_consumer() -> None:
        await start_services()
        event_consumer_task = asyncio.create_task(
            _consume_system_events(system_event_queue, app),
            name="event-consumer",
        )
        background_tasks.append(event_consumer_task)

    try:
        await _start_with_tui_consumer()
        await app.run_async()
    finally:
        await shutdown()


# ---------------------------------------------------------------------------
# Web mode
# ---------------------------------------------------------------------------


async def _run_web(
    *,
    ctx: AppContext,
    event_bus: EventBus,
    system_event_queue: asyncio.Queue,
    start_services: Any,
    shutdown: Any,
) -> None:
    """Run the FastAPI web dashboard as the main interface."""
    import uvicorn

    from p500.web.app import create_app

    fastapi_app = create_app(ctx, event_bus)

    async def _forward_events_to_bus() -> None:
        """Read SystemEvents from the queue and publish to EventBus."""
        while True:
            event = await system_event_queue.get()
            try:
                event_dict = {
                    "event_type": event.event_type,
                    "payload": dict(event.payload),
                    "timestamp": event.timestamp.isoformat(),
                }
                event_bus.publish(event_dict)
            except Exception:
                logger.debug(
                    "Failed to forward system event to EventBus",
                    exc_info=True,
                )

    try:
        await start_services()

        # Forward system events to the EventBus for SSE clients
        forward_task = asyncio.create_task(
            _forward_events_to_bus(), name="event-bus-forwarder"
        )

        logger.info(
            "Starting web dashboard at http://localhost:%d", _WEB_PORT
        )

        # Open browser (best-effort, non-blocking)
        webbrowser.open(f"http://localhost:{_WEB_PORT}")

        # Run uvicorn as a coroutine (blocks until shutdown)
        uvicorn_config = uvicorn.Config(
            app=fastapi_app,
            host="0.0.0.0",
            port=_WEB_PORT,
            log_level="warning",
        )
        server = uvicorn.Server(uvicorn_config)
        await server.serve()

        forward_task.cancel()
        try:
            await forward_task
        except asyncio.CancelledError:
            pass
    finally:
        await shutdown()


# ---------------------------------------------------------------------------
# main() — sync entry point
# ---------------------------------------------------------------------------


def main(tui: bool = False) -> None:
    """Synchronous entry point for the P500 Capital application."""
    asyncio.run(run(tui=tui))


if __name__ == "__main__":
    main()
