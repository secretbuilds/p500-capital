"""Integration tests for SQLite schema, store, and append-only triggers.

Uses in-memory database for fast, isolated tests.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
import aiosqlite
from datetime import datetime, timezone

from p500.db.schema import init_schema
from p500.db.store import DatabaseStore


@pytest_asyncio.fixture
async def store() -> DatabaseStore:
    """Create a DatabaseStore backed by an in-memory SQLite database."""
    db_store = DatabaseStore(db_path=":memory:")
    await db_store.init_db()
    yield db_store
    await db_store.close()


# ── Table existence ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_tables_exist(store: DatabaseStore) -> None:
    """All five required tables are created."""
    expected = {
        "capital_ledger",
        "trades",
        "trader_allocations",
        "portfolio_snapshots",
        "director_decisions",
    }
    async with store.connection() as conn:
        cursor = await conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        rows = await cursor.fetchall()
    table_names = {row[0] for row in rows}
    assert expected.issubset(table_names), f"Missing tables: {expected - table_names}"


# ── Insert and query: capital_ledger ─────────────────────────────────


@pytest.mark.asyncio
async def test_insert_and_get_capital_events(store: DatabaseStore) -> None:
    """Insert capital events and query them back."""
    now = datetime.now(timezone.utc).isoformat()

    await store.insert_capital_event(
        event_type="deposit",
        amount=10000.0,
        balance_after=10000.0,
        trader_id=None,
        description="Initial deposit",
        timestamp=now,
    )
    await store.insert_capital_event(
        event_type="allocation",
        amount=-2000.0,
        balance_after=8000.0,
        trader_id="trader-alpha",
        description="Allocate to trader-alpha",
        timestamp=now,
    )

    events = await store.get_capital_ledger()
    assert len(events) == 2
    assert events[0]["event_type"] == "deposit"
    assert events[1]["event_type"] == "allocation"
    assert events[1]["balance_after"] == 8000.0


# ── Insert and query: trades ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_insert_and_get_trades(store: DatabaseStore) -> None:
    """Insert trades and query by trader."""
    now = datetime.now(timezone.utc).isoformat()

    await store.insert_trade(
        trader_id="trader-alpha",
        market_id="market-123",
        side="buy",
        quantity=10.0,
        price=0.55,
        cost=5.50,
        status="filled",
        reasoning="High-confidence signal",
        timestamp=now,
    )
    await store.insert_trade(
        trader_id="trader-alpha",
        market_id="market-456",
        side="sell",
        quantity=5.0,
        price=0.70,
        cost=3.50,
        status="filled",
        reasoning="Take profit",
        timestamp=now,
    )
    await store.insert_trade(
        trader_id="trader-beta",
        market_id="market-123",
        side="buy",
        quantity=20.0,
        price=0.45,
        cost=9.00,
        status="pending",
        reasoning="Contrarian play",
        timestamp=now,
    )

    alpha_trades = await store.get_trades_by_trader("trader-alpha")
    assert len(alpha_trades) == 2

    beta_trades = await store.get_trades_by_trader("trader-beta")
    assert len(beta_trades) == 1
    assert beta_trades[0]["market_id"] == "market-123"


# ── Insert and query: portfolio_snapshots ────────────────────────────


@pytest.mark.asyncio
async def test_insert_and_get_portfolio_snapshots(store: DatabaseStore) -> None:
    """Insert portfolio snapshots and query history."""
    now = datetime.now(timezone.utc).isoformat()

    await store.insert_portfolio_snapshot(
        total_capital=10000.0,
        allocated_capital=3000.0,
        unallocated_capital=7000.0,
        unrealized_pnl=150.0,
        realized_pnl=0.0,
        active_traders=2,
        open_positions=5,
        timestamp=now,
    )
    await store.insert_portfolio_snapshot(
        total_capital=10150.0,
        allocated_capital=3100.0,
        unallocated_capital=7050.0,
        unrealized_pnl=200.0,
        realized_pnl=50.0,
        active_traders=2,
        open_positions=4,
        timestamp=now,
    )

    history = await store.get_portfolio_history(limit=10)
    assert len(history) == 2
    assert history[0]["total_capital"] == 10000.0


# ── Insert: director_decisions ───────────────────────────────────────


@pytest.mark.asyncio
async def test_insert_director_decision(store: DatabaseStore) -> None:
    """Insert a director decision and verify it exists."""
    now = datetime.now(timezone.utc).isoformat()

    await store.insert_director_decision(
        decision_type="spawn_trader",
        reasoning="Market shows opportunity for momentum strategy",
        action_taken="spawn",
        parameters='{"strategy": "momentum", "allocation": 2000}',
        outcome=None,
        timestamp=now,
    )

    async with store.connection() as conn:
        cursor = await conn.execute("SELECT COUNT(*) FROM director_decisions")
        row = await cursor.fetchone()
    assert row[0] == 1


# ── Upsert: trader_allocations ───────────────────────────────────────


@pytest.mark.asyncio
async def test_upsert_trader_allocation(store: DatabaseStore) -> None:
    """Upsert inserts then updates trader allocation."""
    now = datetime.now(timezone.utc).isoformat()

    await store.upsert_trader_allocation(
        trader_id="trader-alpha",
        strategy="momentum",
        allocated_capital=2000.0,
        status="active",
        config='{"risk_limit": 0.05}',
        timestamp=now,
    )

    # Upsert again with updated capital
    await store.upsert_trader_allocation(
        trader_id="trader-alpha",
        strategy="momentum",
        allocated_capital=3000.0,
        status="active",
        config='{"risk_limit": 0.05}',
        timestamp=now,
    )

    async with store.connection() as conn:
        cursor = await conn.execute(
            "SELECT allocated_capital FROM trader_allocations WHERE trader_id = ?",
            ("trader-alpha",),
        )
        row = await cursor.fetchone()
    assert row[0] == 3000.0

    # Verify only one row (upsert, not duplicate)
    async with store.connection() as conn:
        cursor = await conn.execute("SELECT COUNT(*) FROM trader_allocations")
        row = await cursor.fetchone()
    assert row[0] == 1


# ── Append-only triggers: capital_ledger ─────────────────────────────


@pytest.mark.asyncio
async def test_capital_ledger_rejects_update(store: DatabaseStore) -> None:
    """capital_ledger trigger prevents UPDATE."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_capital_event(
        event_type="deposit",
        amount=10000.0,
        balance_after=10000.0,
        trader_id=None,
        description="Initial deposit",
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
        async with store.connection() as conn:
            await conn.execute(
                "UPDATE capital_ledger SET amount = 99999 WHERE id = 1"
            )


@pytest.mark.asyncio
async def test_capital_ledger_rejects_delete(store: DatabaseStore) -> None:
    """capital_ledger trigger prevents DELETE."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_capital_event(
        event_type="deposit",
        amount=10000.0,
        balance_after=10000.0,
        trader_id=None,
        description="Initial deposit",
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
        async with store.connection() as conn:
            await conn.execute("DELETE FROM capital_ledger WHERE id = 1")


# ── Append-only triggers: director_decisions ────────────────────────


@pytest.mark.asyncio
async def test_director_decisions_rejects_update(store: DatabaseStore) -> None:
    """director_decisions trigger prevents UPDATE."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_director_decision(
        decision_type="spawn_trader",
        reasoning="Opportunity",
        action_taken="spawn",
        parameters="{}",
        outcome=None,
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
        async with store.connection() as conn:
            await conn.execute(
                "UPDATE director_decisions SET reasoning = 'hacked' WHERE id = 1"
            )


@pytest.mark.asyncio
async def test_director_decisions_rejects_delete(store: DatabaseStore) -> None:
    """director_decisions trigger prevents DELETE."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_director_decision(
        decision_type="spawn_trader",
        reasoning="Opportunity",
        action_taken="spawn",
        parameters="{}",
        outcome=None,
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="append-only"):
        async with store.connection() as conn:
            await conn.execute("DELETE FROM director_decisions WHERE id = 1")


# ── Append-only triggers: trades (settled) ──────────────────────────


@pytest.mark.asyncio
async def test_settled_trade_rejects_update(store: DatabaseStore) -> None:
    """Settled trades cannot be updated."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_trade(
        trader_id="trader-alpha",
        market_id="market-123",
        side="buy",
        quantity=10.0,
        price=0.55,
        cost=5.50,
        status="settled",
        reasoning="Test",
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="settled.*immutable"):
        async with store.connection() as conn:
            await conn.execute(
                "UPDATE trades SET price = 0.99 WHERE id = 1"
            )


@pytest.mark.asyncio
async def test_settled_trade_rejects_delete(store: DatabaseStore) -> None:
    """Settled trades cannot be deleted."""
    now = datetime.now(timezone.utc).isoformat()
    await store.insert_trade(
        trader_id="trader-alpha",
        market_id="market-123",
        side="buy",
        quantity=10.0,
        price=0.55,
        cost=5.50,
        status="settled",
        reasoning="Test",
        timestamp=now,
    )

    with pytest.raises(aiosqlite.IntegrityError, match="settled.*immutable"):
        async with store.connection() as conn:
            await conn.execute("DELETE FROM trades WHERE id = 1")


# ── Balance reconciliation ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_reconcile_balance(store: DatabaseStore) -> None:
    """Reconcile balance by replaying capital_ledger."""
    now = datetime.now(timezone.utc).isoformat()

    await store.insert_capital_event(
        event_type="deposit",
        amount=10000.0,
        balance_after=10000.0,
        trader_id=None,
        description="Initial deposit",
        timestamp=now,
    )
    await store.insert_capital_event(
        event_type="allocation",
        amount=-2000.0,
        balance_after=8000.0,
        trader_id="trader-alpha",
        description="Allocate to alpha",
        timestamp=now,
    )
    await store.insert_capital_event(
        event_type="return",
        amount=500.0,
        balance_after=8500.0,
        trader_id="trader-alpha",
        description="Return from alpha",
        timestamp=now,
    )

    is_consistent, computed, recorded = await store.reconcile_balance()
    assert is_consistent is True
    assert computed == 8500.0
    assert recorded == 8500.0


@pytest.mark.asyncio
async def test_reconcile_balance_empty_ledger(store: DatabaseStore) -> None:
    """Reconcile on empty ledger returns consistent with zero balance."""
    is_consistent, computed, recorded = await store.reconcile_balance()
    assert is_consistent is True
    assert computed == 0.0
    assert recorded == 0.0


# ── Portfolio history ordering ───────────────────────────────────────


@pytest.mark.asyncio
async def test_portfolio_history_respects_limit(store: DatabaseStore) -> None:
    """Portfolio history respects the limit parameter."""
    now = datetime.now(timezone.utc).isoformat()

    for i in range(5):
        await store.insert_portfolio_snapshot(
            total_capital=10000.0 + i * 100,
            allocated_capital=3000.0,
            unallocated_capital=7000.0 + i * 100,
            unrealized_pnl=0.0,
            realized_pnl=0.0,
            active_traders=1,
            open_positions=1,
            timestamp=now,
        )

    history = await store.get_portfolio_history(limit=3)
    assert len(history) == 3
