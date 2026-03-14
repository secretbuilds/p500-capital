"""AppContext: shared dependency container for all components.

Holds references to every shared service and state holder so that
FastAPI routes (and other consumers) can access them without global
variables or circular imports.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from p500.capital.state import CapitalState
from p500.config import AppConfig
from p500.db.store import DatabaseStore
from p500.risk.circuit_breakers import CircuitBreakerState
from p500.risk.heat import HeatZone

if TYPE_CHECKING:
    from p500.data.polymarket_ws import PolymarketWSClient
    from p500.data.synth_ws import SynthWSClient
    from p500.data.ws_manager import WSManager
    from p500.director.loop import DirectorLoop
    from p500.execution.paper import PaperTradingEngine
    from p500.main import StateHolder
    from p500.messages import SystemEvent
    from p500.traders.pool import TraderPool


@dataclass
class AppContext:
    """Shared dependency container passed to FastAPI routes.

    All fields are set once during bootstrap; none are mutated after
    construction. Mutable state lives inside the StateHolder wrappers,
    which are read via their ``.get()`` method.
    """

    config: AppConfig
    db_store: DatabaseStore

    # Mutable state holders (read via .get(), set via .set())
    capital_holder: StateHolder[CapitalState]
    heat_holder: StateHolder[HeatZone]
    breaker_holder: StateHolder[CircuitBreakerState]

    # Component references
    trader_pool: TraderPool
    director: DirectorLoop
    paper_engine: PaperTradingEngine

    # Data clients
    synth_client: SynthWSClient
    polymarket_client: PolymarketWSClient
    ws_manager: WSManager

    # Communication queues
    directive_queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    system_event_queue: asyncio.Queue[SystemEvent] = field(
        default_factory=asyncio.Queue,
    )
