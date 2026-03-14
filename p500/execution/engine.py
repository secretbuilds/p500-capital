"""ExecutionEngine protocol (paper vs live)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ExecutionEngine(Protocol):
    """Protocol for trade execution engines.

    Implementations: PaperTradingEngine (simulation), LiveTradingEngine (py-clob-client).
    Switching from paper to live requires implementing the same three methods.
    """

    async def submit_order(
        self,
        ticker: str,
        contract_type: str,
        side: str,
        price: float,
        size: float,
        trader_id: str,
    ) -> Any:
        """Submit a new order. Returns an Order-like object."""
        ...

    async def check_fills(
        self, current_prices: dict[str, float]
    ) -> list[Any]:
        """Check pending orders against current prices. Returns list of Fill-like objects."""
        ...

    async def settle(
        self, ticker: str, contract_type: str, outcome: bool
    ) -> list[Any]:
        """Settle filled positions for a resolved market. Returns list of Settlement-like objects."""
        ...
