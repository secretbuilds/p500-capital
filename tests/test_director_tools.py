"""Tests for Director tool definitions and execute_tool dispatcher."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from p500.capital.state import CapitalState
from p500.director.tools import DIRECTOR_TOOLS, execute_tool
from p500.risk.circuit_breakers import CircuitBreakerState
from p500.risk.heat import HeatZone
from p500.traders.config import TraderConfig


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_capital_state(**overrides: object) -> CapitalState:
    defaults: dict = {
        "total_equity": 10_000.0,
        "reserve": 8_000.0,
        "allocated": {},
        "deployed": {},
        "peak_equity": 10_000.0,
        "starting_capital": 10_000.0,
        "realized_pnl": 0.0,
    }
    defaults.update(overrides)
    return CapitalState(**defaults)


def _make_deps(**overrides: object) -> dict:
    """Build a default dependency dict for execute_tool."""
    pool = MagicMock()
    pool.spawn = AsyncMock(return_value="t-001")
    pool.kill = AsyncMock(return_value={"trader_id": "t-001", "reason": "test", "final_status": "killed"})
    pool.pause = AsyncMock()
    pool.resume = AsyncMock()
    pool.adjust = AsyncMock(return_value=TraderConfig(
        trader_id="t-001",
        strategy_name="momentum",
        ticker="AAPL",
        contract_type="up_down",
        kelly_base=0.30,
    ))
    pool.list_traders = MagicMock(return_value=[])

    capital_state = _make_capital_state()

    knowledge = MagicMock()
    knowledge.read_node = MagicMock(return_value="# Strategy Notes\nSome content.")
    knowledge.write_node = MagicMock()

    db_store = MagicMock()
    db_store.connection = MagicMock()

    defaults: dict = {
        "pool": pool,
        "capital_state": capital_state,
        "capital_manager_fn": MagicMock(),
        "knowledge": knowledge,
        "db_store": db_store,
        "heat_zone": HeatZone.GREEN,
        "breaker_state": CircuitBreakerState(),
        "ws_manager": None,
    }
    defaults.update(overrides)
    return defaults


# ---------------------------------------------------------------------------
# DIRECTOR_TOOLS schema
# ---------------------------------------------------------------------------


class TestDirectorToolsSchema:
    """DIRECTOR_TOOLS list has 12 entries with correct schema structure."""

    def test_has_12_tools(self) -> None:
        assert len(DIRECTOR_TOOLS) == 12

    def test_each_tool_has_required_keys(self) -> None:
        for tool in DIRECTOR_TOOLS:
            assert "name" in tool, f"Tool missing 'name': {tool}"
            assert "description" in tool, f"Tool {tool.get('name')} missing 'description'"
            assert "input_schema" in tool, f"Tool {tool.get('name')} missing 'input_schema'"

    def test_input_schema_is_valid_json_schema(self) -> None:
        for tool in DIRECTOR_TOOLS:
            schema = tool["input_schema"]
            assert schema.get("type") == "object", (
                f"Tool {tool['name']} input_schema type must be 'object'"
            )
            assert "properties" in schema, (
                f"Tool {tool['name']} input_schema missing 'properties'"
            )

    def test_tool_names_are_unique(self) -> None:
        names = [t["name"] for t in DIRECTOR_TOOLS]
        assert len(names) == len(set(names)), "Duplicate tool names found"

    def test_expected_tool_names_present(self) -> None:
        names = {t["name"] for t in DIRECTOR_TOOLS}
        expected = {
            "spawn_trader",
            "kill_trader",
            "pause_trader",
            "resume_trader",
            "adjust_trader",
            "allocate_capital",
            "get_portfolio_summary",
            "get_trader_performance",
            "get_market_conditions",
            "read_knowledge",
            "write_knowledge",
            "query_trades",
        }
        assert names == expected


# ---------------------------------------------------------------------------
# spawn_trader
# ---------------------------------------------------------------------------


class TestSpawnTrader:
    """spawn_trader creates trader via pool."""

    @pytest.mark.asyncio
    async def test_spawn_calls_pool_spawn(self) -> None:
        deps = _make_deps()
        result, new_state = await execute_tool(
            tool_name="spawn_trader",
            tool_input={
                "strategy_name": "momentum",
                "ticker": "AAPL",
                "contract_type": "up_down",
            },
            **deps,
        )
        deps["pool"].spawn.assert_awaited_once()
        assert result["trader_id"] == "t-001"
        assert new_state is None  # spawn doesn't change capital state

    @pytest.mark.asyncio
    async def test_spawn_passes_custom_params(self) -> None:
        deps = _make_deps()
        await execute_tool(
            tool_name="spawn_trader",
            tool_input={
                "strategy_name": "mean_reversion",
                "ticker": "TSLA",
                "contract_type": "closes_above",
                "kelly_base": 0.30,
                "flb_alpha": 1.15,
                "min_edge": 0.08,
            },
            **deps,
        )
        call_args = deps["pool"].spawn.call_args
        config: TraderConfig = call_args[0][0]
        assert config.strategy_name == "mean_reversion"
        assert config.ticker == "TSLA"
        assert config.contract_type == "closes_above"
        assert config.kelly_base == 0.30
        assert config.flb_alpha == 1.15
        assert config.min_edge == 0.08


# ---------------------------------------------------------------------------
# kill_trader
# ---------------------------------------------------------------------------


class TestKillTrader:
    """kill_trader calls pool.kill."""

    @pytest.mark.asyncio
    async def test_kill_calls_pool_kill(self) -> None:
        deps = _make_deps()
        result, new_state = await execute_tool(
            tool_name="kill_trader",
            tool_input={"trader_id": "t-001", "reason": "underperforming"},
            **deps,
        )
        deps["pool"].kill.assert_awaited_once_with("t-001", reason="underperforming")
        assert result["trader_id"] == "t-001"
        assert new_state is None


# ---------------------------------------------------------------------------
# pause_trader / resume_trader
# ---------------------------------------------------------------------------


class TestPauseResumeTrader:
    @pytest.mark.asyncio
    async def test_pause_calls_pool_pause(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="pause_trader",
            tool_input={"trader_id": "t-001"},
            **deps,
        )
        deps["pool"].pause.assert_awaited_once_with("t-001")
        assert result["status"] == "paused"

    @pytest.mark.asyncio
    async def test_resume_calls_pool_resume(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="resume_trader",
            tool_input={"trader_id": "t-001"},
            **deps,
        )
        deps["pool"].resume.assert_awaited_once_with("t-001")
        assert result["status"] == "resumed"


# ---------------------------------------------------------------------------
# adjust_trader
# ---------------------------------------------------------------------------


class TestAdjustTrader:
    @pytest.mark.asyncio
    async def test_adjust_calls_pool_adjust(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="adjust_trader",
            tool_input={"trader_id": "t-001", "changes": {"kelly_base": 0.30}},
            **deps,
        )
        deps["pool"].adjust.assert_awaited_once_with("t-001", kelly_base=0.30)
        assert result["trader_id"] == "t-001"


# ---------------------------------------------------------------------------
# allocate_capital
# ---------------------------------------------------------------------------


class TestAllocateCapital:
    """allocate_capital updates capital state."""

    @pytest.mark.asyncio
    async def test_allocate_returns_new_state(self) -> None:
        new_cs = _make_capital_state(
            reserve=7_000.0,
            allocated={"t-001": 1_000.0},
        )
        allocate_fn = MagicMock(return_value=new_cs)
        deps = _make_deps(capital_manager_fn=allocate_fn)

        result, new_state = await execute_tool(
            tool_name="allocate_capital",
            tool_input={"trader_id": "t-001", "amount": 1_000.0},
            **deps,
        )
        allocate_fn.assert_called_once()
        assert new_state is not None
        assert new_state.reserve == 7_000.0
        assert result["allocated_amount"] == 1_000.0


# ---------------------------------------------------------------------------
# get_portfolio_summary
# ---------------------------------------------------------------------------


class TestGetPortfolioSummary:
    """get_portfolio_summary returns dict with expected keys."""

    @pytest.mark.asyncio
    async def test_returns_summary_dict(self) -> None:
        cs = _make_capital_state(
            total_equity=10_000.0,
            reserve=8_000.0,
            allocated={"t-001": 1_000.0},
            deployed={"t-002": 500.0},
            peak_equity=10_000.0,
            realized_pnl=200.0,
        )
        deps = _make_deps(capital_state=cs)

        result, new_state = await execute_tool(
            tool_name="get_portfolio_summary",
            tool_input={},
            **deps,
        )
        assert new_state is None
        assert result["total_equity"] == 10_000.0
        assert result["reserve"] == 8_000.0
        assert "allocated" in result
        assert "deployed" in result
        assert "heat_zone" in result
        assert "realized_pnl" in result


# ---------------------------------------------------------------------------
# read_knowledge / write_knowledge
# ---------------------------------------------------------------------------


class TestReadKnowledge:
    """read_knowledge returns file content."""

    @pytest.mark.asyncio
    async def test_read_returns_content(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="read_knowledge",
            tool_input={"path": "strategies/momentum.md"},
            **deps,
        )
        deps["knowledge"].read_node.assert_called_once_with("strategies/momentum.md")
        assert result["content"] == "# Strategy Notes\nSome content."


class TestWriteKnowledge:
    """write_knowledge writes file."""

    @pytest.mark.asyncio
    async def test_write_calls_write_node(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="write_knowledge",
            tool_input={
                "path": "strategies/new.md",
                "content": "# New Strategy\nDetails here.",
            },
            **deps,
        )
        deps["knowledge"].write_node.assert_called_once_with(
            "strategies/new.md",
            "# New Strategy\nDetails here.",
        )
        assert result["status"] == "written"


# ---------------------------------------------------------------------------
# query_trades
# ---------------------------------------------------------------------------


class TestQueryTrades:
    """query_trades: valid SELECT works, non-SELECT rejected."""

    @pytest.mark.asyncio
    async def test_valid_select_works(self) -> None:
        # Build a mock connection context manager that supports async cursor
        mock_cursor = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=[])
        mock_cursor.description = [("id",), ("trader_id",)]

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock(return_value=mock_cursor)
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)

        mock_db = MagicMock()
        mock_db.connection = MagicMock(return_value=mock_conn)

        deps = _make_deps(db_store=mock_db)
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT * FROM trades WHERE trader_id = 't-001'"},
            **deps,
        )
        assert "rows" in result

    @pytest.mark.asyncio
    async def test_insert_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "INSERT INTO trades VALUES (1, 'x')"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_update_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "UPDATE trades SET status='done'"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_delete_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "DELETE FROM trades"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_drop_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "DROP TABLE trades"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_select_case_insensitive(self) -> None:
        """Uppercase SELECT should also work."""
        mock_cursor = AsyncMock()
        mock_cursor.fetchall = AsyncMock(return_value=[])
        mock_cursor.description = [("id",)]

        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock(return_value=mock_cursor)
        mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_conn.__aexit__ = AsyncMock(return_value=False)

        mock_db = MagicMock()
        mock_db.connection = MagicMock(return_value=mock_conn)

        deps = _make_deps(db_store=mock_db)
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "  select count(*) from trades  "},
            **deps,
        )
        assert "rows" in result

    @pytest.mark.asyncio
    async def test_semicolon_rejected(self) -> None:
        """Multi-statement queries (semicolons) must be rejected."""
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT 1; DROP TABLE trades"},
            **deps,
        )
        assert "error" in result
        assert "semicolon" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_pragma_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT * FROM trades WHERE PRAGMA"},
            **deps,
        )
        assert "error" in result
        assert "PRAGMA" in result["error"]

    @pytest.mark.asyncio
    async def test_attach_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT ATTACH DATABASE 'x'"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_load_extension_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT load_extension('evil')"},
            **deps,
        )
        assert "error" in result

    @pytest.mark.asyncio
    async def test_disallowed_table_rejected(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="query_trades",
            tool_input={"sql_query": "SELECT * FROM sqlite_master"},
            **deps,
        )
        assert "error" in result
        assert "allowlist" in result["error"]

    @pytest.mark.asyncio
    async def test_allowed_tables_accepted(self) -> None:
        """All five allowed tables should pass validation."""
        allowed = [
            "trades",
            "capital_ledger",
            "portfolio_snapshots",
            "director_decisions",
            "trader_allocations",
        ]
        for table in allowed:
            mock_cursor = AsyncMock()
            mock_cursor.fetchall = AsyncMock(return_value=[])
            mock_cursor.description = [("id",)]

            mock_conn = AsyncMock()
            mock_conn.execute = AsyncMock(return_value=mock_cursor)
            mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
            mock_conn.__aexit__ = AsyncMock(return_value=False)

            mock_db = MagicMock()
            mock_db.connection = MagicMock(return_value=mock_conn)

            deps = _make_deps(db_store=mock_db)
            result, _ = await execute_tool(
                tool_name="query_trades",
                tool_input={"sql_query": f"SELECT * FROM {table} LIMIT 1"},
                **deps,
            )
            assert "rows" in result, f"Table '{table}' should be allowed"


# ---------------------------------------------------------------------------
# get_trader_performance
# ---------------------------------------------------------------------------


class TestGetTraderPerformance:
    @pytest.mark.asyncio
    async def test_returns_performance_data(self) -> None:
        mock_db = MagicMock()
        mock_db.get_trades_by_trader = AsyncMock(return_value=[
            {"id": 1, "trader_id": "t-001", "side": "buy", "cost": 100.0, "status": "won"},
            {"id": 2, "trader_id": "t-001", "side": "buy", "cost": 50.0, "status": "lost"},
        ])
        deps = _make_deps(db_store=mock_db)

        result, _ = await execute_tool(
            tool_name="get_trader_performance",
            tool_input={"trader_id": "t-001"},
            **deps,
        )
        assert result["trader_id"] == "t-001"
        assert result["total_trades"] == 2


# ---------------------------------------------------------------------------
# get_market_conditions
# ---------------------------------------------------------------------------


class TestGetMarketConditions:
    @pytest.mark.asyncio
    async def test_returns_conditions_with_ws(self) -> None:
        mock_ws = MagicMock()
        mock_ws.health = MagicMock(return_value={
            "synth": "connected",
            "polymarket": "connected",
            "massive": "disconnected",
        })
        deps = _make_deps(ws_manager=mock_ws)

        result, _ = await execute_tool(
            tool_name="get_market_conditions",
            tool_input={},
            **deps,
        )
        assert "ws_health" in result
        assert "heat_zone" in result
        assert "breakers_fired" in result

    @pytest.mark.asyncio
    async def test_returns_conditions_without_ws(self) -> None:
        deps = _make_deps(ws_manager=None)
        result, _ = await execute_tool(
            tool_name="get_market_conditions",
            tool_input={},
            **deps,
        )
        assert result["ws_health"] == {}


# ---------------------------------------------------------------------------
# Unknown tool
# ---------------------------------------------------------------------------


class TestUnknownTool:
    @pytest.mark.asyncio
    async def test_unknown_tool_returns_error(self) -> None:
        deps = _make_deps()
        result, _ = await execute_tool(
            tool_name="nonexistent_tool",
            tool_input={},
            **deps,
        )
        assert "error" in result
