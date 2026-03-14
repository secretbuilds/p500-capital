"""Named query constants.

All SQL queries are parameterized — no string interpolation.
"""

# ── Capital Ledger ───────────────────────────────────────────────────

INSERT_CAPITAL_EVENT = """
INSERT INTO capital_ledger
    (event_type, amount, balance_after, trader_id, description, timestamp)
VALUES (?, ?, ?, ?, ?, ?)
"""

SELECT_CAPITAL_LEDGER = """
SELECT id, event_type, amount, balance_after, trader_id, description, timestamp
FROM capital_ledger
ORDER BY id ASC
"""

SELECT_CAPITAL_BALANCE_SUMMARY = """
SELECT
    COALESCE(SUM(amount), 0.0) AS computed_balance,
    (SELECT balance_after FROM capital_ledger ORDER BY id DESC LIMIT 1) AS last_recorded
FROM capital_ledger
"""

# ── Trades ───────────────────────────────────────────────────────────

INSERT_TRADE = """
INSERT INTO trades
    (trader_id, market_id, side, quantity, price, cost, status, reasoning, timestamp)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SELECT_TRADES_BY_TRADER = """
SELECT id, trader_id, market_id, side, quantity, price, cost,
       status, reasoning, timestamp
FROM trades
WHERE trader_id = ?
ORDER BY id ASC
"""

# ── Trader Allocations ──────────────────────────────────────────────

UPSERT_TRADER_ALLOCATION = """
INSERT INTO trader_allocations
    (trader_id, strategy, allocated_capital, status, config, updated_at)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT(trader_id) DO UPDATE SET
    strategy = excluded.strategy,
    allocated_capital = excluded.allocated_capital,
    status = excluded.status,
    config = excluded.config,
    updated_at = excluded.updated_at
"""

# ── Portfolio Snapshots ──────────────────────────────────────────────

INSERT_PORTFOLIO_SNAPSHOT = """
INSERT INTO portfolio_snapshots
    (total_capital, allocated_capital, unallocated_capital,
     unrealized_pnl, realized_pnl, active_traders, open_positions, timestamp)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""

SELECT_PORTFOLIO_HISTORY = """
SELECT id, total_capital, allocated_capital, unallocated_capital,
       unrealized_pnl, realized_pnl, active_traders, open_positions, timestamp
FROM portfolio_snapshots
ORDER BY id ASC
LIMIT ?
"""

# ── Director Decisions ──────────────────────────────────────────────

INSERT_DIRECTOR_DECISION = """
INSERT INTO director_decisions
    (decision_type, reasoning, action_taken, parameters, outcome, timestamp)
VALUES (?, ?, ?, ?, ?, ?)
"""

# ── Recent Trades (newest first) ───────────────────────────────────

SELECT_RECENT_TRADES = """
SELECT id, trader_id, market_id, side, quantity, price, cost,
       status, reasoning, timestamp
FROM trades
ORDER BY id DESC
LIMIT ?
"""

# ── Recent Director Decisions (newest first) ───────────────────────

SELECT_RECENT_DIRECTOR_DECISIONS = """
SELECT id, decision_type, reasoning, action_taken,
       parameters, outcome, timestamp
FROM director_decisions
ORDER BY id DESC
LIMIT ?
"""
