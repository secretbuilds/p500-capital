# P500 Capital -- Implementation Blueprint

*Produced 2026-03-13. This is the build plan for a multi-agent quant trading firm as a Python Textual TUI.*

---

## 1. Task List (Ordered by Build Sequence)

Every task is atomic: one developer agent can implement it given only the task description, the interface contracts in Section 6, and the existing research docs. No task requires understanding the whole system.

---

### T01: Project Scaffold and Configuration

**Description:** Create the directory structure, `pyproject.toml`, `config.py` with environment variables, and all `__init__.py` files. Pin Python 3.12. Define all third-party dependencies (textual, anthropic, websockets, aiosqlite, numpy, scipy, pydantic).

**Files:** `p500/__init__.py`, `p500/config.py`, `pyproject.toml`, all `__init__.py` in every subpackage.

**Dependencies:** None (first task).

**Acceptance Criteria:**
- `uv sync` or `pip install -e .` succeeds.
- `python -c "import p500"` succeeds.
- `config.py` reads `ANTHROPIC_API_KEY`, `SYNTH_API_KEY`, `POLYMARKET_WS_URL`, `POLYGON_API_KEY`, `SQLITE_DB_PATH`, `STARTING_CAPITAL` from environment with sane defaults.
- Every directory has an `__init__.py`.

**Size:** S

---

### T02: Frozen Message Types

**Description:** Define all inter-component message types as frozen dataclasses. These are the system's communication protocol.

**Files:** `p500/messages.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `HumanDirective(text: str, timestamp: datetime)` -- Board to Director.
- `DirectorCommand(command: Literal["spawn","kill","adjust","allocate","recall"], payload: dict, timestamp: datetime)` -- Director to TraderPool.
- `TraderReport(trader_id: str, report_type: Literal["trade_executed","position_update","cycle_complete","error"], details: dict, timestamp: datetime)` -- Trader to Director.
- `HeartbeatPing(source: str, timestamp: datetime)` and `HeartbeatPong(source: str, status: str, timestamp: datetime)`.
- `SystemEvent(event_type: str, payload: dict, timestamp: datetime)` -- for TUI updates.
- All are `@dataclass(frozen=True)`. No mutable fields.
- Unit test verifies immutability (attempting attribute assignment raises `FrozenInstanceError`).

**Size:** S

---

### T03: SQLite Schema and Store

**Description:** Create the database schema and a thin async data access layer using `aiosqlite`. The store exposes pure functions that accept a connection and return new data, never mutating in-place.

**Files:** `p500/db/schema.sql`, `p500/db/store.py`

**Dependencies:** T01

**Acceptance Criteria:**
- Tables: `capital_ledger`, `trader_allocations`, `trades`, `portfolio_snapshots`, `director_decisions` (schemas from convergence.md Section 9).
- `store.py` functions: `init_db(path) -> Connection`, `insert_trade(conn, trade_dict) -> int`, `insert_capital_event(conn, event_dict) -> int`, `insert_portfolio_snapshot(conn, snapshot_dict) -> int`, `insert_director_decision(conn, decision_dict) -> int`, `get_trades_by_trader(conn, trader_id, limit) -> list[dict]`, `get_portfolio_history(conn, limit) -> list[dict]`, `get_capital_ledger(conn, limit) -> list[dict]`, `upsert_trader_allocation(conn, trader_id, config_json, allocated, deployed, status) -> None`.
- All queries are parameterized (no string interpolation).
- Integration test: create in-memory DB, insert records, query them back, verify counts.

**Size:** M

---

### T04: Capital State Manager

**Description:** Implement the immutable `CapitalState` and pure functions to transform it. This is the single source of truth for where every dollar is.

**Files:** `p500/capital/manager.py`, `p500/tests/test_capital.py`

**Dependencies:** T01, T02

**Acceptance Criteria:**
- `CapitalState` is a frozen dataclass with: `total: float`, `reserve: float`, `allocated: dict[str, float]`, `deployed: dict[str, float]`, `peak_equity: float`, `starting_capital: float`.
- Pure functions (all return new `CapitalState`, never mutate):
  - `create_initial(starting_capital: float) -> CapitalState` -- 100% in reserve.
  - `allocate(state, trader_id, amount) -> CapitalState` -- moves from reserve to allocated. Raises `InsufficientReserve` if reserve would drop below 40%.
  - `deploy(state, trader_id, amount) -> CapitalState` -- moves from allocated to deployed. Raises if exceeds trader's allocation.
  - `recall_from_trader(state, trader_id, amount) -> CapitalState` -- moves from allocated back to reserve.
  - `realize_pnl(state, trader_id, pnl_amount) -> CapitalState` -- adjusts total and recalculates peak.
  - `get_deployment_pct(state) -> float`, `get_reserve_pct(state) -> float`.
  - `get_ticker_exposure(state, trader_configs: dict) -> dict[str, float]` -- exposure by ticker.
- Tests: 40% reserve floor enforced, deployment cap enforced, PnL updates peak correctly, all functions return new objects (identity check `state is not new_state`).

**Size:** M

---

### T05: Piecewise-Linear CDF

**Description:** Build a piecewise-linear CDF from Synth's 9 percentile points. Given a threshold T, compute P(close > T).

**Files:** `p500/math/cdf.py`, `p500/tests/test_cdf.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `build_cdf(percentiles: list[tuple[float, float]]) -> PiecewiseCDF` where each tuple is `(probability, price)`. The 9 standard points: 0.5th, 5th, 20th, 35th, 50th, 65th, 80th, 95th, 99.5th percentiles.
- `PiecewiseCDF` is a frozen dataclass or named tuple. Immutable.
- `cdf_at(cdf: PiecewiseCDF, threshold: float) -> float` -- returns F(T) via linear interpolation.
- `survival_at(cdf: PiecewiseCDF, threshold: float) -> float` -- returns 1 - F(T) = P(close > T).
- Extrapolation: returns 0.0 below lowest point, 1.0 above highest point (for F(T)).
- Tests: known percentile points return exact values, midpoints interpolate correctly, edge cases (below min, above max), monotonicity check.

**Size:** S

---

### T06: FLB Debiasing

**Description:** Implement the favorite-longshot bias correction formula.

**Files:** `p500/math/flb.py`, partial additions to `p500/tests/test_cdf.py` or new test file.

**Dependencies:** T01

**Acceptance Criteria:**
- `flb_debias(p_market: float, alpha: float = 1.10) -> float` -- returns `p^alpha / (p^alpha + (1-p)^alpha)`.
- Input validation: `p_market` must be in (0, 1), `alpha` must be in [1.0, 1.30].
- Tests: `flb_debias(0.05, 1.10)` < 0.05 (favorites overpriced), `flb_debias(0.95, 1.10)` > 0.95 (longshots overpriced), `flb_debias(0.50, 1.10) == 0.50` (midpoint is fixed point), `flb_debias(p, 1.0) == p` (identity when alpha=1).

**Size:** S

---

### T07: Bayesian Log-Odds Combination

**Description:** Combine Synth ensemble probability with auxiliary signals using Bayesian inference in log-odds space.

**Files:** `p500/math/bayesian.py`, `p500/tests/test_bayesian.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `logit(p: float) -> float` and `sigmoid(x: float) -> float`.
- `bayesian_combine(p_synth: float, vix: float, event_shrinkage: float, uw_signal: str | None) -> float`.
  - Computes VIX shrinkage: `1 / (1 + 0.05 * max(0, vix - 18))`.
  - Looks up UW likelihood ratio from constant map: `{"strongly_bullish": 2.80, "bullish": 1.571, "neutral": 1.0, "bearish": 0.636, "strongly_bearish": 0.357}`.
  - Combines in log-odds space per the formula in convergence.md Section 5 Step 3.
  - Returns `sigmoid(combined_logit)`.
- `compute_vix_shrinkage(vix: float) -> float`.
- Tests: with neutral UW and no event shrinkage, output equals input Synth probability. VIX=18 gives shrinkage=1.0. VIX=38 gives shrinkage=0.5. Bullish UW shifts probability upward. Output always in (0,1).

**Size:** S

---

### T08: Ensemble Probability

**Description:** Combine three Synth endpoint probabilities into a single ensemble estimate.

**Files:** `p500/math/ensemble.py`

**Dependencies:** T05

**Acceptance Criteria:**
- `ensemble_probability(p_cdf: float, p_builtin: float, p_lp: float, weights: dict | None = None) -> float`.
- Default weights: `{"prediction_percentiles": 0.50, "polymarket_up_down": 0.30, "lp_probabilities": 0.20}`.
- Custom weights must sum to 1.0 (raise `ValueError` otherwise).
- Output is clamped to (0.001, 0.999) to prevent log-odds blowup.
- Tests: default weights produce correct weighted average, custom weights override correctly, weights that do not sum to 1.0 raise error.

**Size:** S

---

### T09: 4-Factor Kelly Sizing

**Description:** Implement the Kelly stack: raw Kelly, Baker-McHale shrinkage, conviction tier, base fractional Kelly.

**Files:** `p500/math/kelly.py`, `p500/tests/test_kelly.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `raw_kelly(p_combined: float, p_debiased: float) -> float` -- `(p - q) / (1 - q)` for binary contracts.
- `baker_mchale_shrinkage(n_trades: int) -> float` -- `n / (n + 1)`. Shrinks toward 0 with few trades.
- `conviction_tier(signals_agree_pct: float) -> tuple[str, float]` -- returns `("A", 1.0)` if >= 80% agree, `("B", 0.5)` if >= 50%, `("C", 0.25)` otherwise.
- `kelly_size(p_combined, p_debiased, bankroll, n_trades, signals_agree_pct, kelly_base=0.25, heat_multiplier=1.0) -> tuple[float, dict]` -- returns `(dollar_position, breakdown_dict)`. Breakdown includes each factor for auditability. Enforces 5% per-trade cap.
- Tests: quarter-Kelly is significantly smaller than full Kelly, Baker-McHale with n=1 cuts by 50%, tier C at 25% agreement, per-trade cap enforced, negative edge returns 0.

**Size:** M

---

### T10: Six Trade Gates

**Description:** Implement the 6 binary gates that must ALL pass before a trade is executed.

**Files:** `p500/math/gates.py`, `p500/tests/test_gates.py`

**Dependencies:** T05, T06, T07

**Acceptance Criteria:**
- Individual gate functions, each returning `(passed: bool, reason: str)`:
  1. `gate_net_edge(edge: float, min_edge: float = 0.05) -> tuple[bool, str]`
  2. `gate_signal_agreement(signals_agree_pct: float, threshold: float = 0.50) -> tuple[bool, str]`
  3. `gate_entropy(p_combined: float, max_normalized_entropy: float = 0.95) -> tuple[bool, str]` -- uses `H_norm = -p*log2(p) - (1-p)*log2(1-p)`.
  4. `gate_vix(vix: float, max_vix: float = 40.0) -> tuple[bool, str]`
  5. `gate_event_filter(hours_to_event: float | None, min_hours: float = 2.0) -> tuple[bool, str]`
  6. `gate_stress_test(edge: float, stress_delta: float = 0.05) -> tuple[bool, str]` -- edge must survive +/- 5pp probability estimation error.
- `all_gates_pass(edge, p_combined, signals_agree_pct, vix, hours_to_event, min_edge, stress_delta) -> tuple[bool, list[tuple[str, bool, str]]]` -- returns overall pass/fail and per-gate results.
- Tests: each gate independently, a scenario where all pass, a scenario where one fails (overall fails), stress test with edge exactly at threshold.

**Size:** M

---

### T11: Risk -- Drawdown Heat System

**Description:** Compute the current heat zone and sizing multiplier from drawdown percentage.

**Files:** `p500/risk/heat.py`

**Dependencies:** T04

**Acceptance Criteria:**
- `HeatZone` enum: `GREEN, YELLOW, ORANGE, RED, BLACK`.
- `compute_heat_zone(drawdown_pct: float) -> HeatZone` -- GREEN 0-10%, YELLOW 10-15%, ORANGE 15-25%, RED 25-35%, BLACK >35%.
- `heat_multiplier(zone: HeatZone) -> float` -- GREEN=1.0, YELLOW=0.75, ORANGE=0.50, RED=0.25, BLACK=0.0.
- `max_per_trade_pct(zone: HeatZone) -> float` -- GREEN=0.05, YELLOW=0.0375, ORANGE=0.025, RED=0.0125, BLACK=0.0.
- `compute_drawdown(current_equity: float, peak_equity: float) -> float`.
- Tests: boundary values (exactly 10%, 15%, etc.), BLACK zone returns 0 multiplier.

**Size:** S

---

### T12: Risk -- Position Limit Hierarchy

**Description:** Enforce the 9-level position limit hierarchy from convergence.md Section 6.

**Files:** `p500/risk/limits.py`

**Dependencies:** T09, T11, T13

**Acceptance Criteria:**
- `apply_limit_hierarchy(raw_kelly: float, baker_mchale: float, tier_mult: float, kelly_base: float, correlation_discount: float, bankroll: float, ticker_exposure: float, type_exposure: float, total_deployed_pct: float, heat_mult: float) -> tuple[float, list[str]]`.
- Returns `(final_position_dollars, audit_trail)` where audit_trail shows how each limit reduced the position.
- Enforces in order: raw Kelly -> BM shrinkage -> tier -> base fractional -> correlation discount -> 5% per-trade -> 15% per-ticker -> 30% up/down or 50% closes-above type cap -> 60% total deployment cap.
- Tests: each limit independently binding, audit trail correctly identifies the binding constraint.

**Size:** M

---

### T13: Risk -- Correlation Discount

**Description:** Compute the correlation discount when multiple positions go in the same direction on correlated tickers.

**Files:** `p500/risk/correlation.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `CORRELATION_MATRIX: dict[tuple[str,str], float]` -- the 5x5 matrix from the spec.
- `correlation_discount(ticker: str, direction: str, existing_positions: list[dict]) -> float` -- each position dict has `{"ticker": str, "direction": str}`. Formula: `1 / (1 + avg_rho * (n_same_direction - 1))`.
- Only counts positions in the same direction.
- Tests: single position returns 1.0, two same-direction SPY+NVDA positions with rho=0.65 returns correct discount, opposite directions do not count.

**Size:** S

---

### T14: Risk -- Circuit Breakers

**Description:** Track and fire circuit breaker conditions.

**Files:** `p500/risk/circuit_breakers.py`

**Dependencies:** T01, T02

**Acceptance Criteria:**
- `CircuitBreakerState` frozen dataclass: `daily_loss_pct: float`, `halt_until: datetime | None`, `consecutive_losing_days: int`, `rolling_brier: float | None`, `vix_halt: bool`.
- `check_circuit_breakers(state: CircuitBreakerState, vix: float) -> tuple[CircuitBreakerState, list[str]]` -- returns new state and list of triggered breaker descriptions.
- Breaker rules from the spec: daily loss >10%/15%/20%, VIX >35, Brier >0.25 over 50 trades, 5 consecutive losing days.
- `update_daily_loss(state, loss_pct) -> CircuitBreakerState`.
- `update_brier(state, new_brier) -> CircuitBreakerState`.
- Tests: each breaker fires at threshold, no false positives below threshold, halt_until is correctly set.

**Size:** M

---

### T15: Paper Trading Engine

**Description:** Simulate trade execution against live WebSocket prices without touching Polymarket. Records fills as if real.

**Files:** `p500/execution/paper.py`, `p500/tests/test_paper_engine.py`

**Dependencies:** T03, T04

**Acceptance Criteria:**
- `PaperTradingEngine` class with methods:
  - `submit_order(ticker, contract_type, side, price, size, trader_id) -> PaperOrder` -- creates a pending order.
  - `check_fills(current_prices: dict) -> list[PaperFill]` -- checks if any pending orders would have filled at current market prices.
  - `settle(ticker, contract_type, outcome: bool) -> list[PaperSettlement]` -- settles all open positions on the given contract.
- `PaperOrder`, `PaperFill`, `PaperSettlement` are frozen dataclasses.
- Simulates realistic fill: limit orders fill when market price reaches order price.
- Writes to `trades` table via `store.py`.
- Tests: order placed, fill triggered when price is reached, settlement computes correct PnL, unfilled orders remain pending.

**Size:** M

---

### T16: Settlement Resolver

**Description:** At 4:15 PM ET, resolve all open daily contracts. Query the settlement source (Yahoo Finance close for closes-above, NASDAQ close for up/down).

**Files:** `p500/execution/resolver.py`

**Dependencies:** T15, T03

**Acceptance Criteria:**
- `resolve_daily_contracts(engine: PaperTradingEngine, settlement_data: dict) -> list[PaperSettlement]`.
- `settlement_data` is `{"ticker": str, "close_price": float, "previous_close": float}`.
- For up/down: outcome = `close_price > previous_close`.
- For closes_above at strike S: outcome = `close_price > S`.
- Updates `trades` table with `status='settled'`, `pnl`, `settled_at`.
- Tests: winning trade yields `size * (1 - entry_price)` profit, losing trade yields `-size * entry_price` loss.

**Size:** S

---

### T17: WebSocket Connection Manager

**Description:** Manage lifecycle of all WebSocket connections with auto-reconnect, exponential backoff, and health tracking.

**Files:** `p500/data/ws_manager.py`

**Dependencies:** T01, T02

**Acceptance Criteria:**
- `WSManager` class:
  - `start() -> None` -- connects all configured WebSocket clients.
  - `stop() -> None` -- graceful shutdown of all connections.
  - `health() -> dict[str, str]` -- per-connection status (connected/reconnecting/failed).
- Each connection runs in its own `asyncio.Task`.
- Auto-reconnect with exponential backoff: 1s, 2s, 4s, 8s, max 60s.
- Emits `SystemEvent` messages on connect/disconnect/reconnect.
- Connection health exposed for the heartbeat system.

**Size:** M

---

### T18: Synth WebSocket Client

**Description:** Connect to Synth's WebSocket API and subscribe to percentile, LP probability, up/down, and volatility channels for each ticker.

**Files:** `p500/data/synth_ws.py`

**Dependencies:** T17

**Acceptance Criteria:**
- `SynthWSClient` class:
  - `subscribe(ticker: str, channels: list[str]) -> None`.
  - `get_percentiles(ticker: str) -> list[tuple[float, float]]` -- returns latest cached 9-point percentile data.
  - `get_lp_probs(ticker: str) -> dict` -- returns latest LP probabilities.
  - `get_up_down(ticker: str) -> float` -- returns latest P(up).
  - `get_volatility(ticker: str) -> dict`.
  - `last_update_time(ticker: str) -> datetime` -- for staleness detection.
- Caches latest data per ticker per channel. Never blocks on cache reads.
- Parses Synth WebSocket message format per `swagger.json`.
- Fallback: if WS is down, fetches from REST endpoints.

**Size:** L

---

### T19: Polymarket WebSocket Client

**Description:** Connect to Polymarket's WebSocket for live orderbook prices and fill notifications.

**Files:** `p500/data/polymarket_ws.py`

**Dependencies:** T17

**Acceptance Criteria:**
- `PolymarketWSClient` class:
  - `subscribe_market(condition_id: str) -> None`.
  - `get_best_bid(condition_id: str) -> float`.
  - `get_best_ask(condition_id: str) -> float`.
  - `get_mid_price(condition_id: str) -> float`.
  - `get_depth(condition_id: str, within_cents: int = 3) -> float` -- USD depth within N cents of best bid/ask.
  - `on_fill(callback: Callable) -> None` -- register callback for fill events.
- Caches latest orderbook snapshot per market.
- Maps ticker + contract_type to Polymarket condition_id.

**Size:** L

---

### T20: Polygon.io WebSocket Client

**Description:** Connect to Polygon.io for real-time pre-market equity quotes.

**Files:** `p500/data/polygon_ws.py`

**Dependencies:** T17

**Acceptance Criteria:**
- `PolygonWSClient` class:
  - `subscribe(ticker: str) -> None`.
  - `get_last_price(ticker: str) -> float`.
  - `get_premarket_gap(ticker: str, previous_close: float) -> float` -- percentage gap.
- Requires `POLYGON_API_KEY` from config.

**Size:** M

---

### T21: Unusual Whales REST Client

**Description:** Fetch options flow sentiment from Unusual Whales API.

**Files:** `p500/data/uw_client.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `UWClient` class:
  - `get_flow_sentiment(ticker: str) -> str` -- returns one of: `strongly_bullish, bullish, neutral, bearish, strongly_bearish`.
  - `get_dark_pool(ticker: str) -> dict | None`.
- Rate-limited: max 1 request per 5 seconds.
- Returns `"neutral"` if API is unreachable (fail-safe).

**Size:** S

---

### T22: Economic Calendar Client

**Description:** Fetch today's and tomorrow's economic events from Finnhub or similar REST API. Compute `event_shrinkage` factor.

**Files:** `p500/data/calendar.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `get_economic_events(date: str) -> list[dict]` -- each dict has `event`, `time_et`, `impact` (low/medium/high).
- `compute_event_shrinkage(events_today: list[dict], events_tomorrow: list[dict]) -> float` -- returns 0.5 if high-impact event today, 0.7 if tomorrow only, 1.0 otherwise.
- `hours_to_next_high_impact_event(events: list[dict], now_et: datetime) -> float | None`.
- Caches daily (events do not change intraday).

**Size:** S

---

### T23: Trader Configuration

**Description:** Define the frozen `TraderConfig` dataclass that fully specifies a trader's behavior.

**Files:** `p500/traders/config.py`

**Dependencies:** T01

**Acceptance Criteria:**
- `TraderConfig` frozen dataclass with all fields from convergence.md Section 5: `trader_id, strategy_name, ticker, contract_type, kelly_base, flb_alpha, min_edge, ensemble_weights, gate_thresholds, entry_window, auxiliary_signals, max_contracts_per_ticker, min_orderbook_depth_usd, paper_trading, paused`.
- `with_changes(config: TraderConfig, **changes) -> TraderConfig` -- returns a new config with specified fields changed (immutable update).
- Validation: `min_edge >= 0.02`, `kelly_base in [0.10, 0.50]`, `flb_alpha in [1.0, 1.30]`, ticker in allowed set.
- `to_dict(config) -> dict` and `from_dict(d: dict) -> TraderConfig` for serialization.

**Size:** S

---

### T24: Synth Edge Strategy

**Description:** Implement the primary strategy: CDF -> ensemble -> Bayesian fusion -> FLB debias -> gates -> Kelly. This is the pure-math pipeline that a trader calls each cycle.

**Files:** `p500/traders/strategies/synth_edge.py`

**Dependencies:** T05, T06, T07, T08, T09, T10

**Acceptance Criteria:**
- `evaluate(config: TraderConfig, synth_data: dict, market_price: float, vix: float, event_shrinkage: float, uw_signal: str | None, existing_positions: list[dict], capital_state: CapitalState, heat_zone: HeatZone, n_historical_trades: int) -> TradeDecision`.
- `TradeDecision` frozen dataclass: `should_trade: bool, side: str, p_combined: float, p_debiased: float, edge: float, kelly_fraction: float, position_size: float, tier: str, gate_results: list, breakdown: dict`.
- Orchestrates the full pipeline in order.
- Never mutates any input.
- The function is deterministic given the same inputs.

**Size:** M

---

### T25: Trader Run Loop

**Description:** The 5-minute async loop that each trader runs. Fetches data, calls strategy, submits orders, reports results.

**Files:** `p500/traders/run.py`

**Dependencies:** T02, T15, T23, T24, T17

**Acceptance Criteria:**
- `async def trader_loop(config: TraderConfig, ws_manager: WSManager, paper_engine: PaperTradingEngine, capital_state_ref: Callable[[], CapitalState], report_queue: asyncio.Queue, command_queue: asyncio.Queue, heat_zone_ref: Callable[[], HeatZone]) -> None`.
- Checks if within entry window. If not, sleeps 60s.
- Checks command_queue for adjust/kill commands.
- Fetches Synth data, market price, VIX, UW signal, calendar.
- Calls `synth_edge.evaluate()`.
- If `should_trade`, submits to `PaperTradingEngine`.
- Reports result via `report_queue.put(TraderReport(...))`.
- Handles exceptions gracefully (logs and continues, never crashes the loop).
- Respects `config.paused` flag.

**Size:** M

---

### T26: Trader Pool Manager

**Description:** Manages the lifecycle of all trader asyncio.Tasks. Spawns, kills, adjusts traders on Director command.

**Files:** `p500/traders/pool.py`

**Dependencies:** T23, T25, T02

**Acceptance Criteria:**
- `TraderPool` class:
  - `spawn(config: TraderConfig) -> str` -- creates asyncio.Task, returns trader_id.
  - `kill(trader_id: str, reason: str) -> dict` -- cancels task, returns summary.
  - `adjust(trader_id: str, changes: dict) -> TraderConfig` -- creates new config via `with_changes`, replaces in registry.
  - `list_traders(status_filter: str = "all") -> list[dict]`.
  - `get_trader(trader_id: str) -> dict | None`.
- Maintains a registry: `dict[str, {"task": Task, "config": TraderConfig, "status": str}]`.
- Maximum 8 concurrent traders enforced.
- Each trader gets its own `command_queue`.

**Size:** M

---

### T27: Knowledge Graph (Skill Graph via Markdown)

**Description:** Implement the Director's memory as a collection of markdown files organized by topic. The Director reads and writes markdown files instead of using Cognee (per the design context specifying "skill graph via markdown files").

**Files:** `p500/memory/skill_graph.py`, `p500/memory/reader.py`, `p500/memory/writer.py`, plus content in `knowledge/` directory (`index.md`, `playbook.md`, subdirectories `strategies/`, `risk/`, `markets/`, `learned/`)

**Dependencies:** T01

**Acceptance Criteria:**
- `SkillGraph` class:
  - `store_insight(observation: str, category: str, tags: list[str]) -> str` -- writes to appropriate markdown file, returns insight_id.
  - `query(question: str, max_results: int = 10) -> list[dict]` -- searches markdown files for relevant content using keyword matching on tags and category.
  - `get_playbook() -> str` -- returns current playbook.md content.
  - `update_playbook(content: str) -> None` -- overwrites playbook with new version.
- Organizes by category: strategies/ for strategy_performance, risk/ for risk_event, markets/ for market_pattern, learned/ for parameter_tuning and trader_lifecycle.
- Each insight is appended as a dated markdown section.
- `index.md` lists all files for quick lookup.

**Size:** M

---

### T28: Director System Prompt and Context Builder

**Description:** Load the Director's system prompt from the existing spec and build the context message array for each decision cycle.

**Files:** `p500/director/prompts.py`, `p500/director/context.py`

**Dependencies:** T02, T27

**Acceptance Criteria:**
- `prompts.py`: `DIRECTOR_SYSTEM_PROMPT: str` loaded from `docs/director-agent-spec.md` Section 1 (the full system prompt block).
- `context.py`: `build_context(reports: list[TraderReport], portfolio_summary: dict, market_conditions: dict, memories: list[dict], human_directives: list[HumanDirective]) -> list[dict]` -- returns Anthropic-format message array.
- Context is structured: portfolio first, then market conditions, then trader reports, then relevant memories, then human directives.
- Total context is truncated if it would exceed 150K tokens (leave room for response).

**Size:** M

---

### T29: Director Tool Implementations

**Description:** Implement the 12 Director tools as callable Python functions that the Director loop invokes when the LLM returns tool_use blocks.

**Files:** `p500/director/tools.py`, `p500/tests/test_director_tools.py`

**Dependencies:** T04, T26, T03, T11, T14, T22, T27

**Acceptance Criteria:**
- Tool registry: `DIRECTOR_TOOLS: list[dict]` -- Anthropic tool definitions (name, description, parameters) for all 12 tools.
- Tool executor: `async def execute_tool(tool_name: str, tool_input: dict, pool: TraderPool, capital: CapitalState, knowledge: SkillGraph, store: Store, heat: HeatZone, breakers: CircuitBreakerState) -> tuple[dict, CapitalState, CircuitBreakerState]`.
- Implements: `spawn_trader`, `kill_trader`, `pause_trader`, `resume_trader`, `adjust_trader`, `allocate_capital`, `get_portfolio_summary`, `get_trader_performance`, `get_market_conditions`, `read_knowledge`, `write_knowledge`, `query_trades`.
- Each tool returns the response dict matching the spec schemas.
- All state-changing tools return new immutable state objects.
- Tests: spawn creates trader in pool, kill removes it, allocate respects limits, portfolio summary aggregates correctly.

**Size:** L

---

### T30: Director Decision Loop

**Description:** The 15-minute async loop that drives the Director. Drains reports, builds context, calls Claude API, executes tool calls, stores insights.

**Files:** `p500/director/loop.py`

**Dependencies:** T28, T29, T02

**Acceptance Criteria:**
- `async def director_loop(anthropic_client, pool: TraderPool, capital_ref: Callable, ws_manager: WSManager, knowledge: SkillGraph, store: Store, report_queue: asyncio.Queue, directive_queue: asyncio.Queue, system_event_queue: asyncio.Queue) -> None`.
- Each cycle: drain report_queue, drain directive_queue, build context, call Claude with tools, execute all tool_use responses (looping until no more tool calls), store cycle summary as insight, emit SystemEvent for TUI, sleep 900s.
- Handles Claude API errors gracefully (retry with backoff, max 3 attempts).
- Logs every decision to `director_decisions` table.
- Emits `SystemEvent` with cycle summary for TUI display.

**Size:** L

---

### T31: Heartbeat Monitor

**Description:** Periodically ping all system components and report health status.

**Files:** `p500/autonomy/heartbeat.py`

**Dependencies:** T02, T17, T26

**Acceptance Criteria:**
- `HeartbeatMonitor` class:
  - `start(interval_seconds: int = 30) -> None` -- begins periodic health checks.
  - `stop() -> None`.
  - `health_report() -> dict` -- returns `{"director": str, "traders": dict, "websockets": dict, "db": str, "overall": str}`.
- Checks: director loop alive, each trader task alive, each WS connection alive, DB accessible.
- Emits `SystemEvent` with health report for TUI.
- Detects stale trader loops (no heartbeat in 3 cycles = flagged).

**Size:** M

---

### T32: Director Watchdog

**Description:** If the Director loop crashes or hangs, the watchdog detects it and initiates degraded mode.

**Files:** `p500/autonomy/watchdog.py`

**Dependencies:** T31, T26

**Acceptance Criteria:**
- `DirectorWatchdog` class:
  - Monitors the Director's asyncio.Task.
  - If Director has not completed a cycle in 20 minutes (cycle is 15 min + 5 min buffer), triggers degraded mode.
  - Degraded mode: pauses all traders (no new trades), emits SystemEvent, attempts Director restart up to 3 times.
  - After 3 failed restarts, halts the system and notifies the Board.
- Emits `SystemEvent` on every state transition.

**Size:** M

---

### T33: Status Lifecycle Manager

**Description:** Manage the status lifecycle of traders and the system (BOOTING -> RUNNING -> DEGRADED -> HALTED).

**Files:** `p500/autonomy/lifecycle.py`

**Dependencies:** T02

**Acceptance Criteria:**
- `SystemStatus` enum: `BOOTING, RUNNING, DEGRADED, HALTED`.
- `TraderStatus` enum: `STARTING, ACTIVE, PAUSED, PAPER, SHUTTING_DOWN, KILLED`.
- `LifecycleManager` class:
  - `transition_system(current: SystemStatus, target: SystemStatus) -> SystemStatus` -- validates transitions (only legal transitions allowed, raises on illegal).
  - `transition_trader(current: TraderStatus, target: TraderStatus) -> TraderStatus` -- validates transitions.
- Legal system transitions: BOOTING->RUNNING, RUNNING->DEGRADED, DEGRADED->RUNNING, RUNNING->HALTED, DEGRADED->HALTED.
- Legal trader transitions: STARTING->ACTIVE, STARTING->PAPER, ACTIVE->PAUSED, PAUSED->ACTIVE, ACTIVE->SHUTTING_DOWN, PAUSED->SHUTTING_DOWN, PAPER->ACTIVE, SHUTTING_DOWN->KILLED.

**Size:** S

---

### T34: Textual App Shell and Main Screen

**Description:** Create the Textual application with the main screen layout. This is the outer frame that all widgets mount into.

**Files:** `p500/tui/app.py`, `p500/tui/screens/main.py`, `p500/tui/styles.tcss`

**Dependencies:** T01, T02

**Acceptance Criteria:**
- `P500App(App)` class with title "P500 Capital".
- Main screen layout with 6 widget mounting areas: firm_overview (top-left), trader_roster (top-center), charts (top-right), brain (middle-left), trade_log (right sidebar), file_manager (left sidebar), board_chat (bottom bar).
- `styles.tcss` defines grid layout, dark theme, color scheme (green/red for PnL, amber for warnings).
- Keybindings: `q` to quit, `t` to toggle trader details, `d` to toggle Director brain, `h` for help.
- Receives `SystemEvent` messages and routes to appropriate widgets.
- App starts and displays static placeholder text in each panel area.

**Size:** M

---

### T35: Firm Overview Widget

**Description:** Panel 1 -- shows bankroll, drawdown, heat zone, circuit breaker status.

**Files:** `p500/tui/widgets/firm_overview.py`

**Dependencies:** T34, T04, T11, T14

**Acceptance Criteria:**
- `FirmOverview(Widget)` class.
- Displays: total equity, starting capital, unrealized PnL, drawdown %, heat zone (color-coded), reserve %, deployment %, active circuit breakers.
- Updates on `SystemEvent` with type `portfolio_update`.
- Heat zone background color changes: green/yellow/orange/red/black.
- Shows "HALTED" banner if circuit breaker active.

**Size:** M

---

### T36: Trader Roster Widget

**Description:** Panel 2 -- grid of all active traders with status, PnL, Brier score.

**Files:** `p500/tui/widgets/trader_roster.py`

**Dependencies:** T34, T26

**Acceptance Criteria:**
- `TraderRoster(Widget)` class.
- Displays a DataTable: columns = trader_id (short), ticker, type, status, allocated, deployed, PnL (today), PnL (total), win_rate, Brier.
- Color-coded: green PnL positive, red negative. Status colors: ACTIVE=green, PAUSED=yellow, PAPER=blue, KILLED=gray.
- Updates on `SystemEvent` with type `trader_update`.
- Click on row opens detail view (future enhancement, not required for MVP).

**Size:** M

---

### T37: Charts Widget (Equity Curve)

**Description:** Panel 3 -- displays the portfolio equity curve over time using Textual's built-in plotting or sparkline.

**Files:** `p500/tui/widgets/charts.py`

**Dependencies:** T34, T03

**Acceptance Criteria:**
- `EquityChart(Widget)` class.
- Displays a sparkline or ASCII chart of equity over time from `portfolio_snapshots` table.
- X-axis: time. Y-axis: total equity.
- Updates on `SystemEvent` with type `portfolio_update`.
- Shows starting capital as a reference line.
- Falls back to text-based display if Textual plotting unavailable.

**Size:** M

---

### T38: Director Brain Widget

**Description:** Panel 4 -- shows the Director's latest reasoning, actions taken, and next planned action.

**Files:** `p500/tui/widgets/brain.py`

**Dependencies:** T34, T30

**Acceptance Criteria:**
- `DirectorBrain(Widget)` class.
- Displays: last cycle timestamp, actions taken (list), reasoning summary, next cycle countdown timer.
- Scrollable log of recent Director decisions.
- Updates on `SystemEvent` with type `director_cycle_complete`.
- Shows "DEGRADED" if Director is down.

**Size:** M

---

### T39: Trade Log Widget

**Description:** Right sidebar -- scrolling log of all trades with details.

**Files:** `p500/tui/widgets/trade_log.py`

**Dependencies:** T34, T03

**Acceptance Criteria:**
- `TradeLog(Widget)` class.
- Shows recent trades in reverse chronological order: timestamp, ticker, side, edge, size, status, PnL.
- Color-coded by outcome: green won, red lost, yellow pending.
- Maximum 100 entries displayed (scrollable).
- Updates on `SystemEvent` with type `trade_executed` or `trade_settled`.

**Size:** M

---

### T40: File Manager Widget (Knowledge Browser)

**Description:** Left sidebar -- browse the knowledge graph markdown files.

**Files:** `p500/tui/widgets/file_manager.py`

**Dependencies:** T34, T27

**Acceptance Criteria:**
- `FileManager(Widget)` class.
- Displays a tree view of the `knowledge/` directory.
- Click on a file shows its content in a read-only text area.
- Shows last-modified timestamp per file.
- Updates when Director stores new insights.

**Size:** M

---

### T41: Board Chat Widget

**Description:** Bottom input -- the human types directives to the Director.

**Files:** `p500/tui/widgets/board_chat.py`

**Dependencies:** T34, T02

**Acceptance Criteria:**
- `BoardChat(Widget)` class.
- Text input field at the bottom of the screen.
- On Enter: wraps text in `HumanDirective` message, puts on directive_queue, displays in chat log.
- Chat log shows both human directives and Director reports (responses).
- Supports command shortcuts: `/status`, `/halt`, `/resume`, `/kill <trader_id>`.

**Size:** M

---

### T42: Main Entry Point and Orchestrator

**Description:** Wire everything together. Start all subsystems, connect queues, launch the Textual app.

**Files:** `p500/main.py`

**Dependencies:** T03, T04, T15, T17, T26, T27, T30, T31, T32, T33, T34

**Acceptance Criteria:**
- `async def main() -> None`:
  1. Load config.
  2. Initialize SQLite DB via `store.init_db()`.
  3. Create `CapitalState` with starting capital.
  4. Create asyncio.Queues: `report_queue`, `directive_queue`, `system_event_queue`.
  5. Create `WSManager`, `PaperTradingEngine`, `TraderPool`, `SkillGraph`.
  6. Start `WSManager.start()`.
  7. Start `HeartbeatMonitor`.
  8. Start `DirectorWatchdog`.
  9. Start `director_loop` as asyncio.Task.
  10. Mount and run `P500App` (Textual's async run).
  11. On shutdown: stop all components gracefully in reverse order.
- Handles SIGINT/SIGTERM for clean shutdown.
- Logs startup sequence to console.

**Size:** L

---

## 2. Critical Path Analysis

The longest dependency chain determines the minimum time to working system:

```
T01 (S) -> T02 (S) -> T04 (M) -> T11 (S) -> T12 (M) -> T24 (M) -> T25 (M) -> T26 (M) -> T29 (L) -> T30 (L) -> T42 (L)
```

Estimated critical path duration:

| Task | Size | Hours |
|------|------|-------|
| T01 Scaffold | S | 0.5 |
| T02 Messages | S | 0.5 |
| T04 Capital | M | 1.5 |
| T11 Heat | S | 0.5 |
| T12 Limits | M | 1.5 |
| T24 Strategy | M | 2.0 |
| T25 Trader Loop | M | 1.5 |
| T26 Pool | M | 1.5 |
| T29 Dir Tools | L | 3.0 |
| T30 Dir Loop | L | 3.0 |
| T42 Main | L | 3.0 |

**Critical path total: ~18.5 hours**

However, with 3-4 parallel developer agents, the wall-clock time drops significantly (see Section 3).

---

## 3. Parallelization Opportunities

Tasks that share no dependencies and can run simultaneously are grouped into waves.

### Wave 1 (after T01): 8 parallel tasks
| Task | Size | What |
|------|------|------|
| T02 | S | Messages |
| T03 | M | DB Schema + Store |
| T05 | S | CDF |
| T06 | S | FLB |
| T07 | S | Bayesian |
| T09 | M | Kelly |
| T13 | S | Correlation |
| T21 | S | UW Client |
| T22 | S | Calendar |
| T23 | S | Trader Config |
| T33 | S | Lifecycle |

### Wave 2 (after Wave 1): 6 parallel tasks
| Task | Size | What |
|------|------|------|
| T04 | M | Capital Manager (needs T02) |
| T08 | S | Ensemble (needs T05) |
| T10 | M | Gates (needs T05, T06, T07) |
| T14 | M | Circuit Breakers (needs T02) |
| T17 | M | WS Manager (needs T02) |
| T27 | M | Knowledge Graph |
| T34 | M | TUI App Shell (needs T02) |

### Wave 3 (after Wave 2): 7 parallel tasks
| Task | Size | What |
|------|------|------|
| T11 | S | Heat System (needs T04) |
| T15 | M | Paper Engine (needs T03, T04) |
| T18 | L | Synth WS (needs T17) |
| T19 | L | Polymarket WS (needs T17) |
| T20 | M | Polygon WS (needs T17) |
| T28 | M | Director Prompts+Context (needs T02, T27) |
| T35-T41 | M each | TUI Widgets (need T34) |

### Wave 4 (after Wave 3): 4 parallel tasks
| Task | Size | What |
|------|------|------|
| T12 | M | Position Limits (needs T09, T11, T13) |
| T16 | S | Settlement Resolver (needs T15) |
| T24 | M | Synth Edge Strategy (needs T05-T10) |
| T31 | M | Heartbeat (needs T17, T26) |

### Wave 5 (after Wave 4): 3 parallel tasks
| Task | Size | What |
|------|------|------|
| T25 | M | Trader Loop (needs T24, T15, T17, T23) |
| T29 | L | Director Tools (needs T04, T26, T03, T11, T14, T22, T27) |

### Wave 6 (after Wave 5): 2 parallel tasks
| Task | Size | What |
|------|------|------|
| T26 | M | Trader Pool (needs T23, T25) |
| T30 | L | Director Loop (needs T28, T29) |

### Wave 7 (final):
| Task | Size | What |
|------|------|------|
| T32 | M | Watchdog (needs T31, T26) |
| T42 | L | Main (needs everything) |

With 4 parallel agents, the wall-clock estimate drops from 18.5 hours to approximately **10-12 hours**.

---

## 4. Build Sequence Recommendation (Earliest Working Demo)

The goal is a running TUI that shows the Director managing at least one paper trader against simulated prices as early as possible. The build order prioritizes a vertical slice over horizontal completeness.

### Milestone 1: Math Core Runs (2 hours, 1 agent)
Build T01, T05, T06, T07, T08, T09, T10. All are pure functions with no I/O. Tests prove correctness. This is the intellectual core.

### Milestone 2: Capital + Risk Run (1.5 hours, 1 agent, parallel with M1)
Build T02, T04, T11, T13, T14. Capital state is immutable and tested. Heat zones compute. Circuit breakers fire.

### Milestone 3: DB + Paper Engine (2 hours, 1 agent, parallel with M1)
Build T03, T15, T16. Paper trades can be submitted and settled against hardcoded prices. Database persists.

### Milestone 4: Single Trader Works (2 hours, after M1+M2)
Build T23, T24, T12 (needs M1 math + M2 risk). The strategy evaluates correctly. T25 (trader loop) runs against a mock data source. T26 (pool) can spawn/kill.

### Milestone 5: Director Decides (3 hours, after M3+M4)
Build T27, T28, T29, T30. Director calls Claude, executes tools, spawns a trader, allocates capital. This is the system's brain coming online.

### Milestone 6: TUI Displays (3 hours, can start in parallel with M4)
Build T34, T35, T36, T37, T38, T39, T41. The TUI shows firm status, trader roster, equity curve, Director brain, trade log, and Board chat.

### Milestone 7: Live Data (3 hours, parallel with M5/M6)
Build T17, T18, T19, T20, T21, T22. WebSocket connections to real data sources.

### Milestone 8: Integration (2 hours, after all above)
Build T31, T32, T33, T40, T42. Wire everything. Heartbeat, watchdog, lifecycle, main entry point.

**First demo-able state: after Milestones 1-5 (~8 hours with 3 parallel agents)**
-- Director spawns a trader, trader evaluates strategy, paper trade executes, result flows back to Director, Director makes next decision. All visible in console logs.

**Full TUI demo: after all milestones (~12 hours with 3-4 parallel agents)**

---

## 5. Cut List (Ordered by Decreasing Expendability)

If running behind, cut from the top. Each item is removed without breaking the core loop.

| Priority | Task(s) | Cut Impact | How to Stub |
|----------|---------|-----------|-------------|
| 1 (cut first) | T20 Polygon WS | Lose pre-market gap signal | Return `None` from `get_premarket_gap()`. Bayesian combination works without it. |
| 2 | T21 UW Client | Lose options flow signal | Return `"neutral"` always. Bayesian LR is 1.0 (no-op). |
| 3 | T40 File Manager Widget | Lose knowledge browser in TUI | Remove the left sidebar panel. Knowledge still works, just not browsable in TUI. |
| 4 | T37 Charts Widget | Lose equity curve visualization | Show total equity as a number in firm overview instead. |
| 5 | T38 Brain Widget | Lose Director reasoning display | Director still works. Log to trade_log instead. |
| 6 | T19 Polymarket WS | Lose live orderbook prices | Use hardcoded or REST-polled prices. Paper engine still works. |
| 7 | T32 Watchdog | Lose Director crash recovery | If Director crashes, system stops. Acceptable for demo. |
| 8 | T31 Heartbeat | Lose health monitoring | Components still work; no dashboard health indicator. |
| 9 | T22 Calendar | Lose event shrinkage | Set `event_shrinkage = 1.0` always. Bayesian still works. |
| 10 (cut last) | T16 Resolver | Lose automatic settlement | Settle manually or skip settlement in demo. |

**Non-negotiable (never cut):**
- T01-T02: Scaffold and messages (everything depends on them).
- T03-T04: DB and capital (the financial backbone).
- T05-T10: Math core (the trading edge).
- T11, T14: Heat system and circuit breakers (risk management).
- T23-T26: Trader config, strategy, loop, pool (the execution layer).
- T27-T30: Knowledge, prompts, tools, Director loop (the intelligence layer).
- T34-T36, T39, T41: Core TUI widgets (the user interface).
- T42: Main entry point.

---

## 6. Integration Points and Contracts

These are the boundaries where separately-built components connect. Each interface is defined precisely enough that both sides can be built independently.

### IP-1: Trader <-> Director (via asyncio.Queue)

**Channel:** Two queues per trader -- `report_queue` (trader->director) and `command_queue` (director->trader).

**Trader sends:**
```python
TraderReport(
    trader_id="trd_abc123",
    report_type="trade_executed",  # or "position_update", "cycle_complete", "error"
    details={
        "ticker": "NVDA",
        "side": "YES",
        "edge": 0.08,
        "position_size": 250.0,
        "p_combined": 0.65,
        "p_market": 0.57,
        "gate_results": [("net_edge", True, "8pp > 5pp"), ...],
        "tier": "B",
    },
    timestamp=datetime.utcnow()
)
```

**Director sends:**
```python
DirectorCommand(
    command="adjust",  # or "spawn", "kill"
    payload={"kelly_base_fraction": 0.19, "reason": "YELLOW heat zone"},
    timestamp=datetime.utcnow()
)
```

---

### IP-2: Director <-> Claude API

**Contract:** Director calls `anthropic.messages.create()` with `tools=DIRECTOR_TOOLS`, receives `tool_use` content blocks.

**Tool call flow:**
1. Director builds context (IP-3).
2. Sends to Claude with 12 tool definitions.
3. Claude returns `tool_use` blocks.
4. Director calls `execute_tool()` for each, capturing return values.
5. Director sends tool results back to Claude (multi-turn if Claude wants more tools).
6. Loop ends when Claude returns a `text` block (final summary).

---

### IP-3: Context Builder <-> Data Sources

**Contract:** `build_context()` aggregates data from multiple sources into a single message array.

**Inputs:**
- `list[TraderReport]` -- drained from report_queue.
- `dict` -- portfolio summary from `get_portfolio_summary()`.
- `dict` -- market conditions from `get_market_conditions()`.
- `list[dict]` -- memories from `SkillGraph.query()`.
- `list[HumanDirective]` -- drained from directive_queue.

**Output:** `list[dict]` -- Anthropic messages format.

---

### IP-4: Strategy <-> Data Layer

**Contract:** The strategy function `synth_edge.evaluate()` receives pre-fetched data as arguments. It never calls data sources directly.

**Data the trader loop must provide:**
```python
synth_data = {
    "percentiles": [(0.005, 558.12), ..., (0.995, 573.41)],  # 9 points
    "p_builtin": 0.64,  # from Synth polymarket/up-down
    "lp_probs": {"above_5pct": 0.35, ...},  # from Synth LP probs
}
market_price = 0.55  # from Polymarket WS
vix = 19.0  # from Polygon or external
event_shrinkage = 1.0  # from calendar.py
uw_signal = "bullish"  # from UW client
```

---

### IP-5: Capital State <-> All Consumers

**Contract:** `CapitalState` is passed by reference (via a `Callable[[], CapitalState]` getter). Any component that needs capital data calls the getter. Only the Director (via tools) and the Main orchestrator create new `CapitalState` objects.

**State flow:** Director tool modifies state -> Main orchestrator stores new state -> All readers see updated state on next access.

---

### IP-6: Paper Engine <-> Trader + Resolver

**Contract:** Traders submit orders. The resolver settles them.

**Trader submits:**
```python
paper_engine.submit_order(
    ticker="NVDA",
    contract_type="up_down",
    side="YES",
    price=0.57,
    size=250.0,
    trader_id="trd_abc123"
) -> PaperOrder(order_id="ord_xyz", status="pending", ...)
```

**Resolver settles:**
```python
resolver.resolve_daily_contracts(
    engine=paper_engine,
    settlement_data={"ticker": "NVDA", "close_price": 135.50, "previous_close": 134.00}
) -> [PaperSettlement(order_id="ord_xyz", outcome=True, pnl=107.50)]
```

---

### IP-7: System Events <-> TUI

**Contract:** All components emit `SystemEvent` messages to a shared `system_event_queue`. The TUI app drains this queue and routes events to widgets.

**Event types and their consumers:**
| event_type | Producer | Consumer Widget |
|-----------|----------|-----------------|
| `portfolio_update` | Director tools, capital manager | FirmOverview, EquityChart |
| `trader_update` | TraderPool | TraderRoster |
| `trade_executed` | Trader loop | TradeLog |
| `trade_settled` | Resolver | TradeLog, FirmOverview |
| `director_cycle_complete` | Director loop | DirectorBrain |
| `health_report` | Heartbeat | FirmOverview |
| `human_directive_ack` | Director loop | BoardChat |
| `system_status_change` | Lifecycle | FirmOverview |

---

### IP-8: TUI <-> Board Chat Input

**Contract:** Board chat widget puts `HumanDirective` messages on `directive_queue`. Director loop drains them at the start of each cycle (or immediately for urgent commands).

---

### IP-9: DB Store <-> All Writers

**Contract:** The store module provides parameterized async functions. No component holds a persistent connection. The connection is passed as an argument.

**Writers:** Director tools (decisions), trader loop (trades), capital manager (ledger), heartbeat (snapshots).

**Readers:** Director tools (performance queries), TUI widgets (display data), resolver (open positions).

---

### IP-10: WSManager <-> Individual WS Clients

**Contract:** WSManager owns all three WS clients. It starts/stops them and reports their health. Each client manages its own subscriptions and data cache independently.

```python
ws_manager.synth.get_percentiles("NVDA")  # returns cached data
ws_manager.polymarket.get_mid_price("condition_abc")  # returns cached data
ws_manager.polygon.get_last_price("NVDA")  # returns cached data
ws_manager.health()  # {"synth": "connected", "polymarket": "reconnecting", "polygon": "connected"}
```

---

## Summary Statistics

| Metric | Value |
|--------|-------|
| Total tasks | 42 |
| Size S (< 1hr) | 14 |
| Size M (1-2hr) | 21 |
| Size L (2-4hr) | 7 |
| Estimated total effort | ~65 hours |
| Critical path (sequential) | ~18.5 hours |
| With 4 parallel agents | ~10-12 hours |
| Non-negotiable tasks | 28 |
| Cuttable tasks | 10 |
| Integration points | 10 |
