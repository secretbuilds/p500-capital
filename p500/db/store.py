"""DatabaseStore: all SQL operations.

Single-writer pattern.  All queries are parameterized (no string
interpolation).  Row results are returned as plain dicts for easy
serialisation; frozen dataclasses are the caller's responsibility.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

import aiosqlite

from p500.db import queries
from p500.db.schema import init_schema

logger = logging.getLogger(__name__)


class DatabaseStore:
    """Async SQLite store using aiosqlite.

    Usage::

        store = DatabaseStore("data/p500.db")
        await store.init_db()
        ...
        await store.close()
    """

    def __init__(self, db_path: str = "data/p500.db") -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    # ── Lifecycle ────────────────────────────────────────────────────

    async def init_db(self) -> None:
        """Open the connection and apply schema (idempotent)."""
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await init_schema(self._conn)
        logger.info("Database initialised at %s", self._db_path)

    async def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[aiosqlite.Connection]:
        """Yield the underlying connection for ad-hoc queries.

        Raises:
            RuntimeError: If init_db() has not been called.
        """
        if self._conn is None:
            raise RuntimeError("DatabaseStore not initialised — call init_db() first")
        yield self._conn

    # ── Helpers ──────────────────────────────────────────────────────

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("DatabaseStore not initialised — call init_db() first")
        return self._conn

    @staticmethod
    def _row_to_dict(row: aiosqlite.Row) -> dict:
        return dict(row)

    # ── Capital Ledger ──────────────────────────────────────────────

    async def insert_capital_event(
        self,
        *,
        event_type: str,
        amount: float,
        balance_after: float,
        trader_id: str | None,
        description: str | None,
        timestamp: str,
    ) -> int:
        """Insert a capital event and return its row id."""
        conn = self._require_conn()
        cursor = await conn.execute(
            queries.INSERT_CAPITAL_EVENT,
            (event_type, amount, balance_after, trader_id, description, timestamp),
        )
        await conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def get_capital_ledger(self) -> list[dict]:
        """Return all capital events ordered by id ascending."""
        conn = self._require_conn()
        cursor = await conn.execute(queries.SELECT_CAPITAL_LEDGER)
        rows = await cursor.fetchall()
        return [self._row_to_dict(r) for r in rows]

    # ── Balance Reconciliation ──────────────────────────────────────

    async def reconcile_balance(self) -> tuple[bool, float, float]:
        """Replay capital_ledger and compare to last recorded balance.

        Returns:
            (is_consistent, computed_balance, last_recorded_balance)
        """
        conn = self._require_conn()
        cursor = await conn.execute(queries.SELECT_CAPITAL_BALANCE_SUMMARY)
        row = await cursor.fetchone()

        computed: float = row["computed_balance"] if row else 0.0  # type: ignore[index]
        recorded: float = row["last_recorded"] if row and row["last_recorded"] is not None else 0.0  # type: ignore[index]

        is_consistent = abs(computed - recorded) < 1e-9
        return is_consistent, computed, recorded

    # ── Trades ──────────────────────────────────────────────────────

    async def insert_trade(
        self,
        *,
        trader_id: str,
        market_id: str,
        side: str,
        quantity: float,
        price: float,
        cost: float,
        status: str,
        reasoning: str | None,
        timestamp: str,
    ) -> int:
        """Insert a trade and return its row id."""
        conn = self._require_conn()
        cursor = await conn.execute(
            queries.INSERT_TRADE,
            (trader_id, market_id, side, quantity, price, cost, status, reasoning, timestamp),
        )
        await conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def get_trades_by_trader(self, trader_id: str) -> list[dict]:
        """Return all trades for a given trader ordered by id ascending."""
        conn = self._require_conn()
        cursor = await conn.execute(queries.SELECT_TRADES_BY_TRADER, (trader_id,))
        rows = await cursor.fetchall()
        return [self._row_to_dict(r) for r in rows]

    # ── Trader Allocations ──────────────────────────────────────────

    async def upsert_trader_allocation(
        self,
        *,
        trader_id: str,
        strategy: str,
        allocated_capital: float,
        status: str,
        config: str | None,
        timestamp: str,
    ) -> None:
        """Insert or update a trader allocation."""
        conn = self._require_conn()
        await conn.execute(
            queries.UPSERT_TRADER_ALLOCATION,
            (trader_id, strategy, allocated_capital, status, config, timestamp),
        )
        await conn.commit()

    # ── Portfolio Snapshots ─────────────────────────────────────────

    async def insert_portfolio_snapshot(
        self,
        *,
        total_capital: float,
        allocated_capital: float,
        unallocated_capital: float,
        unrealized_pnl: float,
        realized_pnl: float,
        active_traders: int,
        open_positions: int,
        timestamp: str,
    ) -> int:
        """Insert a portfolio snapshot and return its row id."""
        conn = self._require_conn()
        cursor = await conn.execute(
            queries.INSERT_PORTFOLIO_SNAPSHOT,
            (
                total_capital,
                allocated_capital,
                unallocated_capital,
                unrealized_pnl,
                realized_pnl,
                active_traders,
                open_positions,
                timestamp,
            ),
        )
        await conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def get_portfolio_history(self, *, limit: int = 100) -> list[dict]:
        """Return portfolio snapshots ordered by id ascending, up to limit."""
        conn = self._require_conn()
        cursor = await conn.execute(queries.SELECT_PORTFOLIO_HISTORY, (limit,))
        rows = await cursor.fetchall()
        return [self._row_to_dict(r) for r in rows]

    # ── Director Decisions ──────────────────────────────────────────

    async def insert_director_decision(
        self,
        *,
        decision_type: str,
        reasoning: str,
        action_taken: str,
        parameters: str | None,
        outcome: str | None,
        timestamp: str,
    ) -> int:
        """Insert a director decision and return its row id."""
        conn = self._require_conn()
        cursor = await conn.execute(
            queries.INSERT_DIRECTOR_DECISION,
            (decision_type, reasoning, action_taken, parameters, outcome, timestamp),
        )
        await conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    # ── Recent Trades (newest first) ────────────────────────────────

    async def get_recent_trades(self, *, limit: int = 50) -> list[dict]:
        """Return the most recent trades, newest first, up to *limit*."""
        conn = self._require_conn()
        cursor = await conn.execute(queries.SELECT_RECENT_TRADES, (limit,))
        rows = await cursor.fetchall()
        return [self._row_to_dict(r) for r in rows]

    # ── Recent Director Decisions (newest first) ────────────────────

    async def get_director_decisions(self, *, limit: int = 20) -> list[dict]:
        """Return the most recent director decisions, newest first."""
        conn = self._require_conn()
        cursor = await conn.execute(
            queries.SELECT_RECENT_DIRECTOR_DECISIONS, (limit,),
        )
        rows = await cursor.fetchall()
        return [self._row_to_dict(r) for r in rows]
