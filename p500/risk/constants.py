"""IMMUTABLE hard-coded safety limits."""

from __future__ import annotations

# ── Capital deployment limits ────────────────────────────────────
MAX_DEPLOYMENT_PCT: float = 0.60   # max 60% of equity deployed
MIN_RESERVE_PCT: float = 0.40     # min 40% of equity in reserve
MAX_PER_TRADE_PCT: float = 0.05   # max 5% of equity per trade
MAX_SINGLE_ORDER_USD: float = 500.0  # absolute cap per single order

# ── Concentration limits ─────────────────────────────────────────
MAX_PER_TICKER_PCT: float = 0.15  # max 15% of equity per ticker
MAX_PER_TRADER_PCT: float = 0.50  # max 50% of equity per trader

# ── Circuit breaker thresholds ──────────────────────────────────
DAILY_LOSS_HALT_PCT: float = 0.10         # 10% daily loss → halt rest of day
DAILY_LOSS_24H_PCT: float = 0.15          # 15% daily loss → halt 24 hours
DAILY_LOSS_CATASTROPHIC_PCT: float = 0.20 # 20% daily loss → halt 72 hours
VIX_HALT_THRESHOLD: float = 35.0          # VIX > 35 → halt
VIX_RESUME_THRESHOLD: float = 30.0        # VIX < 30 → resume
BRIER_HALT_THRESHOLD: float = 0.25        # Brier > 0.25 → halt
CONSECUTIVE_LOSING_DAYS_HALT: int = 5     # 5 losing days → halt 24 hours

# ── Position sizing limits ────────────────────────────────────────
MAX_CONCURRENT_TRADERS: int = 8           # max 8 concurrent trader agents
DRAWDOWN_BLACK_ZONE_PCT: float = 0.35     # 35% drawdown → halt (BLACK zone)
