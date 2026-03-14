"""Tool executor: maps tool names to handlers.

Defines 12 Director tools as JSON schema definitions (DIRECTOR_TOOLS)
for Claude's tool_use, plus a single dispatch executor that routes
tool calls to the appropriate handler.

All state-changing tools return new immutable state objects.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from p500.capital.state import CapitalState
from p500.risk.heat import (
    HeatZone,
    compute_drawdown,
    heat_multiplier,
)
from p500.traders.config import TraderConfig

if TYPE_CHECKING:
    from p500.db.store import DatabaseStore
    from p500.memory.skill_graph import SkillGraph
    from p500.risk.circuit_breakers import CircuitBreakerState
    from p500.traders.pool import TraderPool

logger = logging.getLogger(__name__)


# ── Tool definitions (JSON schema for Claude tool_use) ────────────────


DIRECTOR_TOOLS: list[dict[str, Any]] = [
    {
        "name": "spawn_trader",
        "description": (
            "Spawn a new trader agent with the given strategy, ticker, and "
            "contract type. Returns the new trader_id."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "strategy_name": {
                    "type": "string",
                    "description": "Name of the trading strategy.",
                },
                "ticker": {
                    "type": "string",
                    "description": "Stock ticker symbol (e.g. 'AAPL').",
                },
                "contract_type": {
                    "type": "string",
                    "enum": ["up_down", "closes_above"],
                    "description": "Contract type for the prediction market.",
                },
                "kelly_base": {
                    "type": "number",
                    "description": "Kelly criterion base fraction (default 0.25).",
                },
                "flb_alpha": {
                    "type": "number",
                    "description": "FLB alpha parameter (default 1.10).",
                },
                "min_edge": {
                    "type": "number",
                    "description": "Minimum edge threshold (default 0.05).",
                },
            },
            "required": ["strategy_name", "ticker", "contract_type"],
        },
    },
    {
        "name": "kill_trader",
        "description": "Stop a trader and remove it from the active pool.",
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "ID of the trader to kill.",
                },
                "reason": {
                    "type": "string",
                    "description": "Reason for killing the trader.",
                },
            },
            "required": ["trader_id", "reason"],
        },
    },
    {
        "name": "pause_trader",
        "description": (
            "Pause a trader so it stops placing new trades "
            "but keeps its position."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "ID of the trader to pause.",
                },
            },
            "required": ["trader_id"],
        },
    },
    {
        "name": "resume_trader",
        "description": "Resume a paused trader so it can trade again.",
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "ID of the trader to resume.",
                },
            },
            "required": ["trader_id"],
        },
    },
    {
        "name": "adjust_trader",
        "description": (
            "Adjust a trader's config parameters (kelly_base, flb_alpha, "
            "min_edge, etc.) without restarting it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "ID of the trader to adjust.",
                },
                "changes": {
                    "type": "object",
                    "description": (
                        "Dict of config field names to new values "
                        '(e.g. {"kelly_base": 0.30}).'
                    ),
                },
            },
            "required": ["trader_id", "changes"],
        },
    },
    {
        "name": "allocate_capital",
        "description": (
            "Allocate capital from reserve to a trader. "
            "Returns updated capital state."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "ID of the trader to allocate to.",
                },
                "amount": {
                    "type": "number",
                    "description": "Amount of capital to allocate (positive).",
                },
            },
            "required": ["trader_id", "amount"],
        },
    },
    {
        "name": "get_portfolio_summary",
        "description": (
            "Get current portfolio state: equity, reserve, allocations, "
            "deployments, heat zone, drawdown, and P&L."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_trader_performance",
        "description": (
            "Get trade history and performance metrics (win rate, PnL, "
            "trade count) for a specific trader or all traders."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "trader_id": {
                    "type": "string",
                    "description": "Trader ID (omit for all traders).",
                },
            },
        },
    },
    {
        "name": "get_market_conditions",
        "description": (
            "Get current market conditions: WebSocket health, heat zone, "
            "circuit breaker state, and available price/VIX data."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "read_knowledge",
        "description": "Read a markdown file from the knowledge base.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Path relative to the knowledge directory "
                        "(e.g. 'strategies/momentum.md')."
                    ),
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_knowledge",
        "description": (
            "Write content to a markdown file in the knowledge base. "
            "Creates parent directories if needed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the knowledge directory.",
                },
                "content": {
                    "type": "string",
                    "description": "Markdown content to write.",
                },
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "query_trades",
        "description": (
            "Execute a read-only SQL query against the trades table. "
            "Only SELECT statements are allowed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql_query": {
                    "type": "string",
                    "description": (
                        "A SELECT SQL query "
                        "(e.g. 'SELECT * FROM trades LIMIT 10')."
                    ),
                },
            },
            "required": ["sql_query"],
        },
    },
]


# ── Tool handlers ─────────────────────────────────────────────────────


async def _handle_spawn_trader(
    tool_input: dict,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Spawn a new trader via the pool."""
    trader_id = (
        f"{tool_input['strategy_name']}-{tool_input['ticker']}"
        f"-{uuid.uuid4().hex[:6]}"
    )

    config = TraderConfig(
        trader_id=trader_id,
        strategy_name=tool_input["strategy_name"],
        ticker=tool_input["ticker"],
        contract_type=tool_input["contract_type"],
        kelly_base=tool_input.get("kelly_base", 0.25),
        flb_alpha=tool_input.get("flb_alpha", 1.10),
        min_edge=tool_input.get("min_edge", 0.05),
    )

    returned_id = await pool.spawn(config)
    return {
        "trader_id": returned_id,
        "status": "spawned",
        "config": asdict(config),
    }, None


async def _handle_kill_trader(
    tool_input: dict,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Kill a trader via the pool."""
    result = await pool.kill(
        tool_input["trader_id"],
        reason=tool_input["reason"],
    )
    return result, None


async def _handle_pause_trader(
    tool_input: dict,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Pause a trader via the pool."""
    await pool.pause(tool_input["trader_id"])
    return {
        "trader_id": tool_input["trader_id"],
        "status": "paused",
    }, None


async def _handle_resume_trader(
    tool_input: dict,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Resume a trader via the pool."""
    await pool.resume(tool_input["trader_id"])
    return {
        "trader_id": tool_input["trader_id"],
        "status": "resumed",
    }, None


async def _handle_adjust_trader(
    tool_input: dict,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Adjust a trader's config via the pool."""
    changes = tool_input["changes"]
    new_config = await pool.adjust(tool_input["trader_id"], **changes)
    return {
        "trader_id": tool_input["trader_id"],
        "status": "adjusted",
        "new_config": asdict(new_config),
    }, None


async def _handle_allocate_capital(
    tool_input: dict,
    capital_state: CapitalState,
    capital_manager_fn: Any,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Allocate capital from reserve to a trader."""
    trader_id = tool_input["trader_id"]
    amount = tool_input["amount"]

    new_state = capital_manager_fn(capital_state, trader_id, amount)
    return {
        "trader_id": trader_id,
        "allocated_amount": amount,
        "new_reserve": new_state.reserve,
        "status": "allocated",
    }, new_state


async def _handle_get_portfolio_summary(
    capital_state: CapitalState,
    pool: TraderPool,
    heat_zone: HeatZone,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Return current portfolio state as a dict."""
    drawdown = compute_drawdown(
        capital_state.total_equity,
        capital_state.peak_equity,
    )
    total_deployed = sum(capital_state.deployed.values())
    equity = capital_state.total_equity

    deployment_pct = total_deployed / equity if equity > 0 else 0.0
    reserve_pct = capital_state.reserve / equity if equity > 0 else 0.0

    active_traders = pool.list_traders(status_filter="active")

    return {
        "total_equity": equity,
        "reserve": capital_state.reserve,
        "allocated": dict(capital_state.allocated),
        "deployed": dict(capital_state.deployed),
        "deployment_pct": deployment_pct,
        "reserve_pct": reserve_pct,
        "peak_equity": capital_state.peak_equity,
        "starting_capital": capital_state.starting_capital,
        "realized_pnl": capital_state.realized_pnl,
        "drawdown_pct": drawdown,
        "heat_zone": heat_zone.value,
        "heat_multiplier": heat_multiplier(heat_zone),
        "active_traders": len(active_traders),
    }, None


async def _handle_get_trader_performance(
    tool_input: dict,
    db_store: DatabaseStore,
    pool: TraderPool,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Query DB for trade history, win rate, PnL."""
    trader_id = tool_input.get("trader_id")

    if trader_id is not None:
        trades = await db_store.get_trades_by_trader(trader_id)
        return _compute_performance(trader_id, trades), None

    # All traders
    all_traders = pool.list_traders()
    performances = [
        _compute_performance(
            t["trader_id"],
            await db_store.get_trades_by_trader(t["trader_id"]),
        )
        for t in all_traders
    ]
    return {
        "traders": performances,
        "total_traders": len(performances),
    }, None


def _compute_performance(trader_id: str, trades: list[dict]) -> dict:
    """Compute performance metrics from a list of trade dicts."""
    total = len(trades)
    wins = sum(1 for t in trades if t.get("status") == "won")
    losses = sum(1 for t in trades if t.get("status") == "lost")
    total_cost = sum(t.get("cost", 0.0) for t in trades)
    win_rate = wins / total if total > 0 else 0.0

    return {
        "trader_id": trader_id,
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "total_cost": total_cost,
    }


async def _handle_get_market_conditions(
    heat_zone: HeatZone,
    breaker_state: CircuitBreakerState,
    ws_manager: Any | None = None,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Read from WS client caches (prices, VIX, indicators)."""
    ws_health: dict[str, str] = {}
    if ws_manager is not None:
        ws_health = ws_manager.health()

    return {
        "ws_health": ws_health,
        "heat_zone": heat_zone.value,
        "heat_multiplier": heat_multiplier(heat_zone),
        "breakers_fired": list(breaker_state.breakers_fired),
        "halt_until": breaker_state.halt_until,
        "daily_loss_pct": breaker_state.daily_loss_pct,
        "vix_halt": breaker_state.vix_halt,
    }, None


async def _handle_read_knowledge(
    tool_input: dict,
    knowledge: SkillGraph,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Read a file from the knowledge base."""
    content = knowledge.read_node(tool_input["path"])
    return {"path": tool_input["path"], "content": content}, None


async def _handle_write_knowledge(
    tool_input: dict,
    knowledge: SkillGraph,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Write a file to the knowledge base."""
    knowledge.write_node(tool_input["path"], tool_input["content"])
    return {"path": tool_input["path"], "status": "written"}, None


_ALLOWED_TABLES: frozenset[str] = frozenset({
    "trades",
    "capital_ledger",
    "portfolio_snapshots",
    "director_decisions",
    "trader_allocations",
})

_FORBIDDEN_KEYWORDS: frozenset[str] = frozenset({
    "PRAGMA",
    "ATTACH",
    "DETACH",
    "LOAD_EXTENSION",
})


def _validate_sql(sql_query: str) -> str | None:
    """Validate a SQL query for safety. Returns error message or None."""
    upper = sql_query.upper()

    if not upper.startswith("SELECT"):
        return "Only SELECT queries are allowed."

    if ";" in sql_query:
        return "Multi-statement queries are not allowed (no semicolons)."

    for keyword in _FORBIDDEN_KEYWORDS:
        if keyword in upper:
            return f"Forbidden keyword: {keyword}"

    # Extract words to check table references
    # Simple token scan: any word following FROM or JOIN must be allowed
    tokens = upper.split()
    for i, token in enumerate(tokens):
        if token in ("FROM", "JOIN"):
            if i + 1 < len(tokens):
                # Strip common suffixes like commas, parens
                table_name = tokens[i + 1].strip("(),").lower()
                if table_name and table_name not in _ALLOWED_TABLES:
                    return (
                        f"Table '{table_name}' is not in the allowlist. "
                        f"Allowed: {', '.join(sorted(_ALLOWED_TABLES))}"
                    )

    return None


async def _handle_query_trades(
    tool_input: dict,
    db_store: DatabaseStore,
    **_kw: Any,
) -> tuple[dict, CapitalState | None]:
    """Execute a SELECT-only query on the trades table.

    Security: validates that the query starts with SELECT, rejects
    multi-statement queries, forbidden keywords (PRAGMA, ATTACH, etc.),
    and enforces a table name allowlist. PRAGMA query_only=ON for
    defense in depth.
    """
    sql_query = tool_input["sql_query"].strip()

    validation_error = _validate_sql(sql_query)
    if validation_error is not None:
        return {
            "error": validation_error,
            "rejected_query": sql_query,
        }, None

    try:
        async with db_store.connection() as conn:
            await conn.execute("PRAGMA query_only = ON")
            try:
                cursor = await conn.execute(sql_query)
                rows = await cursor.fetchall()
                columns = (
                    [desc[0] for desc in cursor.description]
                    if cursor.description
                    else []
                )
                result_rows = [
                    dict(zip(columns, row)) for row in rows
                ]
            finally:
                await conn.execute("PRAGMA query_only = OFF")

        return {
            "rows": result_rows,
            "row_count": len(result_rows),
            "columns": columns,
        }, None
    except Exception as exc:
        logger.warning("query_trades failed: %s", exc)
        return {"error": str(exc)}, None


# ── Dispatch table ────────────────────────────────────────────────────

_TOOL_DISPATCH: dict[str, Any] = {
    "spawn_trader": _handle_spawn_trader,
    "kill_trader": _handle_kill_trader,
    "pause_trader": _handle_pause_trader,
    "resume_trader": _handle_resume_trader,
    "adjust_trader": _handle_adjust_trader,
    "allocate_capital": _handle_allocate_capital,
    "get_portfolio_summary": _handle_get_portfolio_summary,
    "get_trader_performance": _handle_get_trader_performance,
    "get_market_conditions": _handle_get_market_conditions,
    "read_knowledge": _handle_read_knowledge,
    "write_knowledge": _handle_write_knowledge,
    "query_trades": _handle_query_trades,
}


# ── Single dispatch executor ─────────────────────────────────────────


async def execute_tool(
    tool_name: str,
    tool_input: dict,
    pool: TraderPool,
    capital_state: CapitalState,
    capital_manager_fn: Any,
    knowledge: SkillGraph,
    db_store: DatabaseStore,
    heat_zone: HeatZone,
    breaker_state: CircuitBreakerState,
    ws_manager: Any | None = None,
) -> tuple[dict, CapitalState | None]:
    """Execute a Director tool by name.

    Routes to the appropriate handler, passing all dependencies as
    keyword arguments. Each handler extracts only what it needs.

    Returns:
        (result_dict, new_capital_state_or_None)
        result_dict is sent back to the LLM.
        new_capital_state is non-None only for state-changing capital ops.
    """
    handler = _TOOL_DISPATCH.get(tool_name)
    if handler is None:
        logger.warning("Unknown tool requested: %s", tool_name)
        return {"error": f"Unknown tool: {tool_name}"}, None

    try:
        return await handler(
            tool_input=tool_input,
            pool=pool,
            capital_state=capital_state,
            capital_manager_fn=capital_manager_fn,
            knowledge=knowledge,
            db_store=db_store,
            heat_zone=heat_zone,
            breaker_state=breaker_state,
            ws_manager=ws_manager,
        )
    except Exception as exc:
        logger.exception("Tool %s failed", tool_name)
        return {"error": f"Tool {tool_name} failed: {exc}"}, None
