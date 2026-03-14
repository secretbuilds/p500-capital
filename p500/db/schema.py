"""Schema creation, migrations, and append-only triggers.

All DDL is idempotent (IF NOT EXISTS).  Triggers enforce the append-only
invariant on audit tables: capital_ledger, director_decisions, and
settled trades.
"""

from __future__ import annotations

import aiosqlite

# ── Table DDL ────────────────────────────────────────────────────────

_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS capital_ledger (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type      TEXT    NOT NULL,
        amount          REAL    NOT NULL,
        balance_after   REAL    NOT NULL,
        trader_id       TEXT,
        description     TEXT,
        timestamp       TEXT    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trades (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        trader_id   TEXT    NOT NULL,
        market_id   TEXT    NOT NULL,
        side        TEXT    NOT NULL,
        quantity    REAL    NOT NULL,
        price       REAL    NOT NULL,
        cost        REAL    NOT NULL,
        status      TEXT    NOT NULL,
        reasoning   TEXT,
        timestamp   TEXT    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trader_allocations (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        trader_id           TEXT    NOT NULL UNIQUE,
        strategy            TEXT    NOT NULL,
        allocated_capital   REAL    NOT NULL,
        status              TEXT    NOT NULL,
        config              TEXT,
        updated_at          TEXT    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS portfolio_snapshots (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        total_capital       REAL    NOT NULL,
        allocated_capital   REAL    NOT NULL,
        unallocated_capital REAL    NOT NULL,
        unrealized_pnl      REAL    NOT NULL,
        realized_pnl        REAL    NOT NULL,
        active_traders      INTEGER NOT NULL,
        open_positions      INTEGER NOT NULL,
        timestamp           TEXT    NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS director_decisions (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        decision_type   TEXT    NOT NULL,
        reasoning       TEXT    NOT NULL,
        action_taken    TEXT    NOT NULL,
        parameters      TEXT,
        outcome         TEXT,
        timestamp       TEXT    NOT NULL
    )
    """,
)

# ── Append-only triggers ────────────────────────────────────────────
#
# capital_ledger and director_decisions: fully append-only (no UPDATE/DELETE).
# trades: settled trades are immutable (UPDATE/DELETE blocked when status = 'settled').

_TRIGGERS: tuple[str, ...] = (
    # capital_ledger — fully append-only
    """
    CREATE TRIGGER IF NOT EXISTS capital_ledger_no_update
    BEFORE UPDATE ON capital_ledger
    BEGIN
        SELECT RAISE(ABORT, 'capital_ledger is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS capital_ledger_no_delete
    BEFORE DELETE ON capital_ledger
    BEGIN
        SELECT RAISE(ABORT, 'capital_ledger is append-only');
    END
    """,
    # director_decisions — fully append-only
    """
    CREATE TRIGGER IF NOT EXISTS director_decisions_no_update
    BEFORE UPDATE ON director_decisions
    BEGIN
        SELECT RAISE(ABORT, 'director_decisions is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS director_decisions_no_delete
    BEFORE DELETE ON director_decisions
    BEGIN
        SELECT RAISE(ABORT, 'director_decisions is append-only');
    END
    """,
    # trades — settled trades are immutable
    """
    CREATE TRIGGER IF NOT EXISTS trades_settled_no_update
    BEFORE UPDATE ON trades
    WHEN OLD.status = 'settled'
    BEGIN
        SELECT RAISE(ABORT, 'settled trades are immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trades_settled_no_delete
    BEFORE DELETE ON trades
    WHEN OLD.status = 'settled'
    BEGIN
        SELECT RAISE(ABORT, 'settled trades are immutable');
    END
    """,
)


async def init_schema(conn: aiosqlite.Connection) -> None:
    """Create all tables and triggers (idempotent).

    Args:
        conn: An open aiosqlite connection.
    """
    for ddl in _TABLES:
        await conn.execute(ddl)
    for trigger in _TRIGGERS:
        await conn.execute(trigger)
    await conn.commit()
