# P500 Capital

**An autonomous AI-powered trading firm that finds mispriced Polymarket equity contracts using Synth probabilistic forecasts.**

P500 Capital is a multi-agent quant system that ingests real-time prediction data from Synth (Bittensor SN50), live orderbook prices from Polymarket, and pre-market signals from Polygon.io -- then runs a deterministic math pipeline to identify edges, size positions via Kelly criterion, and execute paper trades through a full risk management stack.

---

## Architecture

```
                          +-----------+
                          |   Board   |  (Human oversight via TUI chat)
                          +-----+-----+
                                |
                          +-----v-----+
                          |  Director  |  (AI CEO -- Claude Opus)
                          +-----+-----+
                                |
                  +-------------+-------------+
                  |             |             |
             +----v----+  +----v----+  +----v----+
             | Trader1 |  | Trader2 |  | TraderN |  (Hybrid AI workers)
             +----+----+  +----+----+  +----+----+
                  |             |             |
                  +------+------+------+------+
                         |
              +----------v----------+
              |    Paper Trading    |
              |       Engine       |
              +---------+----------+
                        |
    +-------------------+-------------------+
    |                   |                   |
+---v---+         +-----v-----+       +----v----+
| Synth |         | Polymarket|       | Polygon |
|  WS   |         |    WS     |       |   WS    |
+---+---+         +-----+-----+       +----+----+
    |                   |                   |
    +-------------------+-------------------+
                        |
              +---------v----------+
              |   Math Pipeline    |
              |  CDF -> Bayesian   |
              |  -> FLB -> Ensemble|
              |  -> Kelly -> Gates |
              +---------+----------+
                        |
              +---------v----------+
              |    Risk Engine     |
              | 9-level hierarchy  |
              | Heat zones + CBs  |
              +--------------------+
```

**Data flow:** Three WebSocket feeds stream into the math pipeline, which computes a fair probability for each contract. The risk engine applies position limits, drawdown-based heat zones, and circuit breakers. The Director AI reviews the portfolio on three cadences and can override or halt trading. The Board (human) retains veto power through a TUI chat interface.

---

## Key Features

- **Multi-agent firm hierarchy** -- Board (Human) -> Director (AI CEO) -> Traders (Hybrid AI Workers), modeled on a real trading firm org chart
- **Three Director decision modes:**
  - *Monitoring Pulse* (every 15 min) -- routine portfolio health check
  - *Strategic Review* (daily at 4:30 PM ET) -- full LLM-driven analysis with tool use
  - *Emergency Override* (event-driven) -- immediate action on circuit breaker trips or Board commands
- **Deterministic math pipeline:** CDF construction -> Bayesian log-odds fusion -> FLB debias -> 3-endpoint ensemble -> 4-factor Kelly sizing -> 6 binary trade gates
- **9-level risk limit hierarchy** -- each level only reduces, never increases position size: raw Kelly -> Baker-McHale shrinkage -> conviction tier -> fractional Kelly -> heat multiplier -> per-trade cap (5%) -> per-ticker cap (15%) -> type budget cap (30%) -> deployment cap (60%)
- **5-zone heat system** -- GREEN / YELLOW / ORANGE / RED / BLACK drawdown zones that progressively scale down position sizes to zero
- **Circuit breakers** (6 rules) -- daily loss cascades (10%/15%/20%), VIX halt with hysteresis, Brier score halt, consecutive losing day halt -- with automatic recovery
- **Paper trading engine** -- full order lifecycle (pending -> filled -> settled) with real Polymarket WebSocket prices
- **Textual TUI** -- Tokyo Night themed terminal interface with live panels for firm status, trader cards, brain activity, charts, audit log, and Board chat
- **Append-only SQLite audit trail** -- every capital movement, trade, and Director decision is immutably recorded
- **869+ tests** across 37 test modules, including 41 system-level eval cases covering cross-module integration, SQL injection defense, immutability invariants, and full trading loop simulation

---

## Quick Start

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- Claude Max subscription (for Director AI -- uses `claude` CLI, no API key needed)

### Installation

```bash
# Clone the repository
git clone https://github.com/your-org/p500-capital.git
cd p500-capital

# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install with dev dependencies
uv pip install -e ".[dev]"

# Configure environment
cp .env.example .env
# Edit .env and fill in your SYNTH_API_KEY (required)
# Optionally add POLYGON_API_KEY for pre-market data
```

### Run

```bash
# Launch the TUI
python -m p500

# Run the test suite
pytest
```

---

## Data Sources

| Source | Transport | Data |
|--------|-----------|------|
| **Synth** (Bittensor SN50) | WebSocket | Prediction percentiles (9-point CDF), up/down probabilities, LP probabilities |
| **Polymarket** | Public WebSocket | Live orderbook, contract mid-prices, trade events |
| **Polygon.io** | WebSocket / REST | Pre-market quotes, RSI, SMA technical indicators |

Synth is the primary signal. Its probabilistic forecasts are generated by a decentralized network of miners on Bittensor Subnet 50, scored by CRPS (Continuous Ranked Probability Score). P500 Capital treats Synth probabilities as the prior and fuses them with auxiliary signals via Bayesian inference.

---

## Math Pipeline

The pipeline is fully deterministic -- no LLM involvement, no randomness. Each step is a pure function with comprehensive input validation.

| Step | Module | What it does |
|------|--------|-------------|
| **1. CDF** | `p500.math.cdf` | Builds a piecewise-linear CDF from Synth's 9 percentile points. Evaluates P(close > strike) via linear interpolation. |
| **2. Bayesian** | `p500.math.bayesian` | Fuses the Synth prior with auxiliary signals (UW options flow, pre-market gap) in log-odds space. VIX-based shrinkage dampens signals during high volatility. |
| **3. FLB Debias** | `p500.math.flb` | Corrects favorite-longshot bias in Polymarket prices using the power-law formula `p^a / (p^a + (1-p)^a)` with alpha=1.10. |
| **4. Ensemble** | `p500.math.ensemble` | Weighted average of three Synth endpoints: prediction percentiles (50%), up/down (30%), LP probabilities (20%). Clamped to (0.001, 0.999). |
| **5. Kelly** | `p500.math.kelly` | 4-factor position sizing: raw Kelly fraction * Baker-McHale shrinkage * conviction tier * fractional Kelly base (0.25x). |
| **6. Trade Gates** | `p500.math.gates` | 6 binary pass/fail gates: minimum edge, signal agreement, entropy ceiling, VIX ceiling, event filter, stress test. All must pass. |

---

## Risk Management

### Heat Zones

Drawdown-based position scaling that automatically throttles risk as losses mount:

| Zone | Drawdown | Sizing Multiplier | Max Per Trade |
|------|----------|-------------------|---------------|
| GREEN | 0 -- 10% | 1.00x | 5% |
| YELLOW | 10 -- 15% | 0.75x | 4% |
| ORANGE | 15 -- 25% | 0.50x | 3% |
| RED | 25 -- 35% | 0.25x | 1% |
| BLACK | 35%+ | 0.00x (halted) | 0% |

### Circuit Breakers

| Rule | Trigger | Action |
|------|---------|--------|
| Daily loss 10% | Intraday P&L < -10% | Halt rest of day |
| Daily loss 15% | Intraday P&L < -15% | Halt 24 hours |
| Daily loss 20% | Intraday P&L < -20% | Halt 72 hours |
| VIX halt | VIX > 35 (resume < 30) | Halt until VIX drops (hysteresis) |
| Brier halt | Rolling Brier > 0.25 | Halt until score improves |
| Losing streak | 5 consecutive losing days | Halt 24 hours |

### Position Limits

- **Per trade:** 5% of equity
- **Per ticker:** 15% of equity
- **Per contract type:** 30% of equity
- **Total deployment:** 60% of equity (40% always in reserve)
- **Per order:** $500 absolute cap

---

## Project Structure

```
p500/
  autonomy/       # Heartbeat & supervisor (liveness monitoring)
  capital/         # Immutable capital state machine & allocation manager
  config.py        # Pydantic settings from .env
  data/            # WebSocket clients (Synth, Polymarket, Polygon, UW)
  db/              # Append-only SQLite schema, queries, store
  director/        # AI CEO: 3-mode loop, context builder, tool definitions
  execution/       # Paper & live trading engines, wallet abstraction
  llm/             # Claude CLI wrapper, system prompts
  math/            # Deterministic pipeline: CDF, Bayesian, FLB, ensemble, Kelly, gates
  memory/          # Skill graph & persistent memory (reader/writer)
  messages.py      # Typed message bus (DirectorReport, TraderReport, SystemEvent)
  risk/            # Heat zones, circuit breakers, 9-level limit hierarchy, constants
  traders/         # Trader agent pool, runner, strategy configs
  tui/             # Textual app, panels, sidebar, Tokyo Night styles
tests/             # 37 test modules, 869+ unit & integration tests
knowledge/         # Curated market knowledge (strategies, risk rules, market structure)
docs/              # Architecture docs, implementation blueprints, research
```

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Language | Python 3.12 |
| TUI Framework | [Textual](https://textual.textualize.io/) |
| Async Runtime | asyncio |
| Database | [aiosqlite](https://github.com/omnilib/aiosqlite) (append-only SQLite) |
| Numerics | NumPy, SciPy |
| WebSockets | [websockets](https://websockets.readthedocs.io/) |
| Validation | [Pydantic](https://docs.pydantic.dev/) v2, pydantic-settings |
| AI Director | Claude Opus via `claude` CLI (Claude Max) |
| Package Manager | [uv](https://docs.astral.sh/uv/) / pip + hatchling |

---

## Hackathon

Built for the **Synth Predictive Intelligence Hackathon** (March 14--16, 2026).

**Category:** Best Equities Application

P500 Capital demonstrates how Synth's probabilistic forecasts can power a full autonomous trading operation -- from raw prediction data to sized, risk-managed paper trades -- with AI agents making strategic decisions and humans retaining oversight through a real-time terminal interface.

---

## License

MIT
