"""FastAPI application factory and route definitions.

All routes read shared state from the AppContext singleton — no
component instantiation happens here.  State reads are synchronous
(StateHolder.get()) and safe in single-threaded asyncio.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from p500.context import AppContext
from p500.messages import HumanDirective
from p500.risk.heat import (
    compute_drawdown,
    heat_multiplier,
    max_per_trade_pct,
)
from p500.risk.circuit_breakers import is_halted
from p500.web.events import EventBus, sse_endpoint

logger = logging.getLogger(__name__)

# Start time — set once when the module loads
_START_TIME = datetime.now(tz=timezone.utc)

# Directory containing static frontend assets
_STATIC_DIR = Path(__file__).parent / "static"


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class DirectiveRequest(BaseModel):
    """Body for POST /api/director/directive."""

    text: str


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


def create_app(ctx: AppContext, event_bus: EventBus) -> FastAPI:
    """Build and return the FastAPI application with all routes mounted."""
    app = FastAPI(
        title="P500 Capital Dashboard",
        version="0.1.0",
    )

    # Store references on app.state for middleware/dependency access
    app.state.ctx = ctx
    app.state.event_bus = event_bus

    # -- API routes --------------------------------------------------------

    @app.get("/api/portfolio")
    async def get_portfolio() -> dict[str, Any]:
        capital = ctx.capital_holder.get()
        total_equity = capital.total_equity
        reserve = capital.reserve
        reserve_pct = reserve / total_equity if total_equity > 0 else 0.0
        total_deployed = (
            sum(capital.deployed.values()) if capital.deployed else 0.0
        )
        deployment_pct = (
            total_deployed / total_equity if total_equity > 0 else 0.0
        )
        drawdown_pct = compute_drawdown(total_equity, capital.peak_equity)

        return {
            "total_equity": total_equity,
            "reserve": reserve,
            "reserve_pct": reserve_pct,
            "deployment_pct": deployment_pct,
            "allocated": dict(capital.allocated),
            "deployed": dict(capital.deployed),
            "peak_equity": capital.peak_equity,
            "starting_capital": capital.starting_capital,
            "realized_pnl": capital.realized_pnl,
            "drawdown_pct": drawdown_pct,
        }

    @app.get("/api/portfolio/history")
    async def get_portfolio_history(limit: int = 100) -> list[dict[str, Any]]:
        return await ctx.db_store.get_portfolio_history(limit=limit)

    @app.get("/api/risk")
    async def get_risk() -> dict[str, Any]:
        heat_zone = ctx.heat_holder.get()
        breaker = ctx.breaker_holder.get()
        capital = ctx.capital_holder.get()
        drawdown_pct = compute_drawdown(
            capital.total_equity, capital.peak_equity,
        )
        now_iso = datetime.now(tz=timezone.utc).isoformat()

        return {
            "heat_zone": heat_zone.value,
            "drawdown_pct": drawdown_pct,
            "heat_multiplier": heat_multiplier(heat_zone),
            "max_per_trade_pct": max_per_trade_pct(heat_zone),
            "circuit_breaker": {
                "daily_loss_pct": breaker.daily_loss_pct,
                "halt_until": breaker.halt_until,
                "consecutive_losing_days": breaker.consecutive_losing_days,
                "rolling_brier": breaker.rolling_brier,
                "vix_halt": breaker.vix_halt,
                "breakers_fired": list(breaker.breakers_fired),
                "is_halted": is_halted(breaker, now_iso),
            },
        }

    @app.get("/api/traders")
    async def get_traders() -> list[dict[str, Any]]:
        traders = ctx.trader_pool.list_traders()
        results: list[dict[str, Any]] = []
        for trader in traders:
            info: dict[str, Any] = {
                "trader_id": trader["trader_id"],
                "ticker": trader["ticker"],
                "contract_type": trader["contract_type"],
                "status": trader["status"],
            }
            # Try to get trade count from db
            try:
                trades = await ctx.db_store.get_trades_by_trader(
                    trader["trader_id"],
                )
                info["trade_count"] = len(trades)
            except Exception:
                info["trade_count"] = 0
            results.append(info)
        return results

    @app.get("/api/trades")
    async def get_trades(limit: int = 50) -> list[dict[str, Any]]:
        return await ctx.db_store.get_recent_trades(limit=limit)

    @app.get("/api/market/{ticker}")
    async def get_market(ticker: str) -> dict[str, Any]:
        percentiles = ctx.synth_client.get_percentiles(ticker)
        lp_probs = ctx.synth_client.get_lp_probs(ticker)
        up_down = ctx.synth_client.get_up_down(ticker)
        volatility = ctx.synth_client.get_volatility(ticker)
        last_update = ctx.synth_client.last_update_time_for(ticker)

        yes_price = ctx.polymarket_client.get_price_for_ticker(ticker, "up_down")
        no_price = ctx.polymarket_client.get_price_for_ticker(ticker, "closes_above")

        return {
            "ticker": ticker,
            "synth": {
                "percentiles": percentiles,
                "lp_probs": lp_probs,
                "up_down": up_down,
                "volatility": volatility,
                "last_update": (
                    last_update.isoformat() if last_update else None
                ),
            },
            "polymarket": {
                "yes_price": yes_price,
                "no_price": no_price,
            },
        }

    @app.get("/api/director/decisions")
    async def get_director_decisions(
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        return await ctx.db_store.get_director_decisions(limit=limit)

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        ws_health = ctx.ws_manager.health()
        uptime_seconds = (
            datetime.now(tz=timezone.utc) - _START_TIME
        ).total_seconds()

        return {
            "status": "running",
            "websockets": ws_health,
            "director_mode": "autonomous",
            "uptime_seconds": round(uptime_seconds, 1),
        }

    @app.post("/api/director/directive")
    async def post_directive(body: DirectiveRequest) -> dict[str, str]:
        directive = HumanDirective(
            text=body.text,
            timestamp=datetime.now(tz=timezone.utc),
        )
        await ctx.directive_queue.put(directive)
        return {"status": "queued", "text": body.text}

    @app.get("/api/events/stream")
    async def events_stream(request: Request) -> Any:
        return await sse_endpoint(request, event_bus)

    # -- Static files & SPA catch-all ------------------------------------

    os.makedirs(_STATIC_DIR, exist_ok=True)

    # Mount static files if directory is non-empty
    app.mount(
        "/static",
        StaticFiles(directory=str(_STATIC_DIR)),
        name="static",
    )

    @app.get("/{full_path:path}")
    async def spa_catch_all(full_path: str) -> Any:
        """Serve index.html for all non-API, non-static routes (SPA)."""
        index_path = _STATIC_DIR / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path))
        return JSONResponse(
            {"error": "Frontend not built yet. Place index.html in p500/web/static/"},
            status_code=404,
        )

    return app
