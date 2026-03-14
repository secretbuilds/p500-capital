"""PaperTradingEngine implementation.

Simulates trade execution against live WS prices. Records fills as if real.
Protocol-based: switching to live requires implementing the same ExecutionEngine
protocol with py-clob-client.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from p500.risk.constants import MAX_SINGLE_ORDER_USD

_VALID_SIDES = frozenset({"YES", "NO"})


# ── Frozen dataclasses ───────────────────────────────────────────


@dataclass(frozen=True)
class PaperOrder:
    """An order submitted to the paper trading engine."""

    order_id: str
    ticker: str
    contract_type: str
    side: str
    price: float
    size: float
    trader_id: str
    timestamp: str
    status: str


@dataclass(frozen=True)
class PaperFill:
    """A fill generated when a pending order matches current market prices."""

    order_id: str
    fill_price: float
    size: float
    timestamp: str


@dataclass(frozen=True)
class PaperSettlement:
    """A settlement generated when a market resolves."""

    order_id: str
    ticker: str
    contract_type: str
    side: str
    entry_price: float
    size: float
    outcome: bool
    pnl: float
    timestamp: str


# ── Internal mutable state container ────────────────────────────

@dataclass
class _OrderRecord:
    """Mutable internal record tracking order lifecycle.

    The PaperTradingEngine uses these internally and exposes
    only frozen dataclasses via its public API.
    """

    order: PaperOrder
    fill_price: float | None = None
    settled: bool = False


# ── Paper Trading Engine ─────────────────────────────────────────


class PaperTradingEngine:
    """Simulates trade execution for paper trading.

    Implements the ExecutionEngine protocol. All orders are tracked
    in-memory via an order registry keyed by order_id.
    """

    def __init__(self, db_store: Any | None = None) -> None:
        self._db_store = db_store
        self._orders: dict[str, _OrderRecord] = {}

    # ── submit_order ──────────────────────────────────────────

    async def submit_order(
        self,
        ticker: str,
        contract_type: str,
        side: str,
        price: float,
        size: float,
        trader_id: str,
    ) -> PaperOrder:
        """Submit a new paper order with validation."""
        _validate_order_params(side=side, price=price, size=size)

        order = PaperOrder(
            order_id=str(uuid.uuid4()),
            ticker=ticker,
            contract_type=contract_type,
            side=side,
            price=price,
            size=size,
            trader_id=trader_id,
            timestamp=_now_iso(),
            status="pending",
        )
        self._orders[order.order_id] = _OrderRecord(order=order)
        return order

    # ── check_fills ───────────────────────────────────────────

    async def check_fills(
        self, current_prices: dict[str, float]
    ) -> list[PaperFill]:
        """Fill pending orders at current market price (no slippage)."""
        fills: list[PaperFill] = []

        for record in self._orders.values():
            if record.order.status != "pending":
                continue

            price_key = _make_price_key(record.order)
            current_price = current_prices.get(price_key)
            if current_price is None:
                continue

            fill = PaperFill(
                order_id=record.order.order_id,
                fill_price=current_price,
                size=record.order.size,
                timestamp=_now_iso(),
            )
            fills.append(fill)

            # Update internal state: mark as filled and record fill price
            record.order = _with_status(record.order, "filled")
            record.fill_price = current_price

        return fills

    # ── settle ────────────────────────────────────────────────

    async def settle(
        self, ticker: str, contract_type: str, outcome: bool
    ) -> list[PaperSettlement]:
        """Settle filled positions for a resolved market."""
        settlements: list[PaperSettlement] = []

        for record in self._orders.values():
            if record.settled:
                continue
            if record.order.status != "filled":
                continue
            if record.order.ticker != ticker:
                continue
            if record.order.contract_type != contract_type:
                continue

            assert record.fill_price is not None  # noqa: S101 — invariant
            pnl = _compute_pnl(
                side=record.order.side,
                entry_price=record.fill_price,
                size=record.order.size,
                outcome=outcome,
            )

            settlement = PaperSettlement(
                order_id=record.order.order_id,
                ticker=ticker,
                contract_type=contract_type,
                side=record.order.side,
                entry_price=record.fill_price,
                size=record.order.size,
                outcome=outcome,
                pnl=pnl,
                timestamp=_now_iso(),
            )
            settlements.append(settlement)
            record.settled = True

        return settlements

    # ── Query helpers ─────────────────────────────────────────

    def get_open_positions(self) -> list[PaperOrder]:
        """Return all filled, unsettled orders."""
        return [
            record.order
            for record in self._orders.values()
            if record.order.status == "filled" and not record.settled
        ]

    def get_position_pnl(self, order_id: str, current_price: float) -> float:
        """Compute unrealized PnL for a single position."""
        record = self._orders.get(order_id)
        if record is None:
            raise KeyError(f"Unknown order_id: {order_id}")

        if record.fill_price is None:
            raise KeyError(f"Order {order_id} has not been filled")

        return _compute_unrealized_pnl(
            side=record.order.side,
            entry_price=record.fill_price,
            size=record.order.size,
            current_price=current_price,
        )


# ── Pure helper functions ────────────────────────────────────────


def _validate_order_params(*, side: str, price: float, size: float) -> None:
    """Validate order parameters. Raises ValueError on invalid input."""
    if side not in _VALID_SIDES:
        msg = f"Invalid side '{side}': must be 'YES' or 'NO'"
        raise ValueError(msg)

    if not (0.0 < price < 1.0):
        msg = f"Invalid price {price}: must be between 0 and 1 (exclusive)"
        raise ValueError(msg)

    if size <= 0.0:
        msg = f"Invalid size {size}: must be positive"
        raise ValueError(msg)

    if size > MAX_SINGLE_ORDER_USD:
        msg = f"Size {size} exceeds MAX_SINGLE_ORDER_USD ({MAX_SINGLE_ORDER_USD})"
        raise ValueError(msg)


def _make_price_key(order: PaperOrder) -> str:
    """Build the price lookup key: 'TICKER:contract_type:SIDE'."""
    return f"{order.ticker}:{order.contract_type}:{order.side}"


def _with_status(order: PaperOrder, new_status: str) -> PaperOrder:
    """Return a new PaperOrder with an updated status (immutable update)."""
    return PaperOrder(
        order_id=order.order_id,
        ticker=order.ticker,
        contract_type=order.contract_type,
        side=order.side,
        price=order.price,
        size=order.size,
        trader_id=order.trader_id,
        timestamp=order.timestamp,
        status=new_status,
    )


def _compute_pnl(
    *, side: str, entry_price: float, size: float, outcome: bool
) -> float:
    """Compute realized PnL for a settled position.

    YES side, YES wins: pnl = size * (1 - entry_price)
    YES side, NO wins:  pnl = -size * entry_price
    NO side, NO wins:   pnl = size * (1 - entry_price)
    NO side, YES wins:  pnl = -size * entry_price
    """
    position_wins = (side == "YES" and outcome) or (side == "NO" and not outcome)

    if position_wins:
        return size * (1.0 - entry_price)
    return -size * entry_price


def _compute_unrealized_pnl(
    *, side: str, entry_price: float, size: float, current_price: float
) -> float:
    """Compute unrealized PnL based on current market price.

    YES side: pnl = size * (current_price - entry_price)
    NO side:  pnl = size * (entry_price - current_price)
    """
    if side == "YES":
        return size * (current_price - entry_price)
    return size * (entry_price - current_price)


def _now_iso() -> str:
    """Return current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()
