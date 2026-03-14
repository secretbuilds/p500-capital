"""Tests for paper trading engine."""

from __future__ import annotations

import pytest

from p500.execution.engine import ExecutionEngine
from p500.execution.paper import (
    PaperFill,
    PaperOrder,
    PaperSettlement,
    PaperTradingEngine,
)
from p500.risk.constants import MAX_SINGLE_ORDER_USD


# ── Protocol compliance ─────────────────────────────────────────


class TestProtocolCompliance:
    def test_paper_engine_implements_execution_protocol(self) -> None:
        engine = PaperTradingEngine()
        assert isinstance(engine, ExecutionEngine)


# ── submit_order ─────────────────────────────────────────────────


class TestSubmitOrder:
    @pytest.mark.asyncio
    async def test_creates_paper_order_with_correct_fields(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order(
            ticker="AAPL",
            contract_type="price_above",
            side="YES",
            price=0.65,
            size=100.0,
            trader_id="trader_alpha",
        )
        assert isinstance(order, PaperOrder)
        assert order.ticker == "AAPL"
        assert order.contract_type == "price_above"
        assert order.side == "YES"
        assert order.price == 0.65
        assert order.size == 100.0
        assert order.trader_id == "trader_alpha"
        assert order.status == "pending"
        assert len(order.order_id) > 0
        assert len(order.timestamp) > 0

    @pytest.mark.asyncio
    async def test_order_id_is_unique(self) -> None:
        engine = PaperTradingEngine()
        order1 = await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        order2 = await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        assert order1.order_id != order2.order_id

    @pytest.mark.asyncio
    async def test_max_single_order_usd_enforced(self) -> None:
        engine = PaperTradingEngine()
        with pytest.raises(ValueError, match="MAX_SINGLE_ORDER_USD"):
            await engine.submit_order(
                "AAPL", "price_above", "YES", 0.65, MAX_SINGLE_ORDER_USD + 1.0, "t1"
            )

    @pytest.mark.asyncio
    async def test_exact_max_single_order_usd_allowed(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order(
            "AAPL", "price_above", "YES", 0.65, MAX_SINGLE_ORDER_USD, "t1"
        )
        assert order.size == MAX_SINGLE_ORDER_USD

    @pytest.mark.asyncio
    async def test_invalid_side_raises(self) -> None:
        engine = PaperTradingEngine()
        with pytest.raises(ValueError, match="side"):
            await engine.submit_order("AAPL", "price_above", "MAYBE", 0.65, 100.0, "t1")

    @pytest.mark.asyncio
    async def test_invalid_price_raises(self) -> None:
        engine = PaperTradingEngine()
        with pytest.raises(ValueError, match="price"):
            await engine.submit_order("AAPL", "price_above", "YES", 1.5, 100.0, "t1")
        with pytest.raises(ValueError, match="price"):
            await engine.submit_order("AAPL", "price_above", "YES", -0.1, 100.0, "t1")

    @pytest.mark.asyncio
    async def test_invalid_size_raises(self) -> None:
        engine = PaperTradingEngine()
        with pytest.raises(ValueError, match="size"):
            await engine.submit_order("AAPL", "price_above", "YES", 0.65, 0.0, "t1")
        with pytest.raises(ValueError, match="size"):
            await engine.submit_order("AAPL", "price_above", "YES", 0.65, -10.0, "t1")


# ── check_fills ──────────────────────────────────────────────────


class TestCheckFills:
    @pytest.mark.asyncio
    async def test_pending_order_fills_at_current_price(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        fills = await engine.check_fills({"AAPL:price_above:YES": 0.63})
        assert len(fills) == 1
        assert fills[0].order_id == order.order_id
        assert fills[0].fill_price == 0.63
        assert fills[0].size == 100.0

    @pytest.mark.asyncio
    async def test_fill_is_paper_fill_type(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        fills = await engine.check_fills({"AAPL:price_above:YES": 0.63})
        assert isinstance(fills[0], PaperFill)

    @pytest.mark.asyncio
    async def test_already_filled_order_not_refilled(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        fills1 = await engine.check_fills({"AAPL:price_above:YES": 0.63})
        assert len(fills1) == 1
        fills2 = await engine.check_fills({"AAPL:price_above:YES": 0.60})
        assert len(fills2) == 0

    @pytest.mark.asyncio
    async def test_no_price_for_ticker_leaves_order_pending(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        fills = await engine.check_fills({"MSFT:price_above:YES": 0.50})
        assert len(fills) == 0

    @pytest.mark.asyncio
    async def test_multiple_orders_fill_independently(self) -> None:
        engine = PaperTradingEngine()
        o1 = await engine.submit_order("AAPL", "price_above", "YES", 0.65, 100.0, "t1")
        o2 = await engine.submit_order("MSFT", "price_above", "NO", 0.40, 200.0, "t2")
        fills = await engine.check_fills({
            "AAPL:price_above:YES": 0.63,
            "MSFT:price_above:NO": 0.38,
        })
        assert len(fills) == 2
        fill_ids = {f.order_id for f in fills}
        assert o1.order_id in fill_ids
        assert o2.order_id in fill_ids


# ── settle ───────────────────────────────────────────────────────


class TestSettle:
    @pytest.mark.asyncio
    async def test_yes_win_pnl_for_yes_side(self) -> None:
        """YES wins: PnL = size * (1 - entry_price)."""
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 1
        s = settlements[0]
        assert isinstance(s, PaperSettlement)
        assert s.outcome is True
        assert s.side == "YES"
        assert s.pnl == pytest.approx(100.0 * (1.0 - 0.60))  # +40.0

    @pytest.mark.asyncio
    async def test_yes_loss_pnl_for_yes_side(self) -> None:
        """YES loses (NO wins): PnL = -size * entry_price."""
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        settlements = await engine.settle("AAPL", "price_above", outcome=False)
        assert len(settlements) == 1
        s = settlements[0]
        assert s.outcome is False
        assert s.pnl == pytest.approx(-100.0 * 0.60)  # -60.0

    @pytest.mark.asyncio
    async def test_no_win_pnl_for_no_side(self) -> None:
        """NO wins: PnL for NO side = size * (1 - entry_price)."""
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "NO", 0.40, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:NO": 0.40})
        settlements = await engine.settle("AAPL", "price_above", outcome=False)
        assert len(settlements) == 1
        s = settlements[0]
        assert s.side == "NO"
        assert s.pnl == pytest.approx(100.0 * (1.0 - 0.40))  # +60.0

    @pytest.mark.asyncio
    async def test_no_loss_pnl_for_no_side(self) -> None:
        """YES wins: PnL for NO side = -size * entry_price."""
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "NO", 0.40, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:NO": 0.40})
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 1
        s = settlements[0]
        assert s.pnl == pytest.approx(-100.0 * 0.40)  # -40.0

    @pytest.mark.asyncio
    async def test_settle_only_affects_matching_ticker_and_contract(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.submit_order("MSFT", "price_above", "YES", 0.50, 100.0, "t2")
        await engine.check_fills({
            "AAPL:price_above:YES": 0.60,
            "MSFT:price_above:YES": 0.50,
        })
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 1
        assert settlements[0].ticker == "AAPL"

    @pytest.mark.asyncio
    async def test_pending_orders_not_settled(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        # Don't fill it
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 0

    @pytest.mark.asyncio
    async def test_settlement_fields_populated(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        s = settlements[0]
        assert s.ticker == "AAPL"
        assert s.contract_type == "price_above"
        assert s.side == "YES"
        assert s.entry_price == 0.60
        assert s.size == 100.0
        assert len(s.timestamp) > 0


# ── get_open_positions ───────────────────────────────────────────


class TestGetOpenPositions:
    @pytest.mark.asyncio
    async def test_returns_only_filled_unsettled(self) -> None:
        engine = PaperTradingEngine()
        # Submit two orders, fill only the first
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.submit_order("MSFT", "price_above", "YES", 0.50, 100.0, "t2")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})

        positions = engine.get_open_positions()
        assert len(positions) == 1
        assert positions[0].ticker == "AAPL"

    @pytest.mark.asyncio
    async def test_settled_orders_not_in_open_positions(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        await engine.settle("AAPL", "price_above", outcome=True)

        positions = engine.get_open_positions()
        assert len(positions) == 0

    @pytest.mark.asyncio
    async def test_empty_when_no_orders(self) -> None:
        engine = PaperTradingEngine()
        positions = engine.get_open_positions()
        assert positions == []


# ── get_position_pnl ─────────────────────────────────────────────


class TestGetPositionPnl:
    @pytest.mark.asyncio
    async def test_unrealized_pnl_yes_side_price_up(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        # Current price 0.70 → unrealized PnL = size * (current - entry)
        pnl = engine.get_position_pnl(order.order_id, 0.70)
        assert pnl == pytest.approx(100.0 * (0.70 - 0.60))  # +10.0

    @pytest.mark.asyncio
    async def test_unrealized_pnl_yes_side_price_down(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:YES": 0.60})
        pnl = engine.get_position_pnl(order.order_id, 0.50)
        assert pnl == pytest.approx(100.0 * (0.50 - 0.60))  # -10.0

    @pytest.mark.asyncio
    async def test_unrealized_pnl_no_side(self) -> None:
        engine = PaperTradingEngine()
        order = await engine.submit_order("AAPL", "price_above", "NO", 0.40, 100.0, "t1")
        await engine.check_fills({"AAPL:price_above:NO": 0.40})
        # NO side: value goes up when YES price goes down
        # unrealized PnL = size * (entry - current) for NO side
        pnl = engine.get_position_pnl(order.order_id, 0.30)
        assert pnl == pytest.approx(100.0 * (0.40 - 0.30))  # +10.0

    @pytest.mark.asyncio
    async def test_unknown_order_raises(self) -> None:
        engine = PaperTradingEngine()
        with pytest.raises(KeyError):
            engine.get_position_pnl("nonexistent-id", 0.50)


# ── Multiple orders same ticker ──────────────────────────────────


class TestMultipleOrdersSameTicker:
    @pytest.mark.asyncio
    async def test_tracked_independently(self) -> None:
        engine = PaperTradingEngine()
        o1 = await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        o2 = await engine.submit_order("AAPL", "price_above", "YES", 0.70, 200.0, "t2")
        fills = await engine.check_fills({"AAPL:price_above:YES": 0.65})
        assert len(fills) == 2

        # Each has its own fill price
        fill_map = {f.order_id: f for f in fills}
        assert fill_map[o1.order_id].fill_price == 0.65
        assert fill_map[o2.order_id].fill_price == 0.65

        # But different sizes
        assert fill_map[o1.order_id].size == 100.0
        assert fill_map[o2.order_id].size == 200.0

    @pytest.mark.asyncio
    async def test_settle_resolves_all_matching(self) -> None:
        engine = PaperTradingEngine()
        await engine.submit_order("AAPL", "price_above", "YES", 0.60, 100.0, "t1")
        await engine.submit_order("AAPL", "price_above", "NO", 0.40, 150.0, "t2")
        await engine.check_fills({
            "AAPL:price_above:YES": 0.60,
            "AAPL:price_above:NO": 0.40,
        })
        settlements = await engine.settle("AAPL", "price_above", outcome=True)
        assert len(settlements) == 2


# ── Immutability ─────────────────────────────────────────────────


class TestImmutability:
    def test_paper_order_is_frozen(self) -> None:
        order = PaperOrder(
            order_id="abc",
            ticker="AAPL",
            contract_type="price_above",
            side="YES",
            price=0.65,
            size=100.0,
            trader_id="t1",
            timestamp="2026-01-01T00:00:00Z",
            status="pending",
        )
        with pytest.raises(AttributeError):
            order.price = 0.99  # type: ignore[misc]

    def test_paper_fill_is_frozen(self) -> None:
        fill = PaperFill(
            order_id="abc",
            fill_price=0.63,
            size=100.0,
            timestamp="2026-01-01T00:00:00Z",
        )
        with pytest.raises(AttributeError):
            fill.fill_price = 0.50  # type: ignore[misc]

    def test_paper_settlement_is_frozen(self) -> None:
        settlement = PaperSettlement(
            order_id="abc",
            ticker="AAPL",
            contract_type="price_above",
            side="YES",
            entry_price=0.60,
            size=100.0,
            outcome=True,
            pnl=40.0,
            timestamp="2026-01-01T00:00:00Z",
        )
        with pytest.raises(AttributeError):
            settlement.pnl = 999.0  # type: ignore[misc]
