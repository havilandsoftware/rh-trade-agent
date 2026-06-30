# rh-trade-agent

Autonomous trading research agent. Runs a 15-minute pipeline cycle. All trading is simulated (mock trades only — `ROBINHOOD_ENABLED=false` always). Goal: grow $5,000 to $1,000,000 over 5 years using historical backtesting and multi-strategy signal synthesis.

---

## Hard Rules (enforce in every PR)

- Never commit directly to `main` — feature branches + PRs only
- Never hard-delete mock_trades — use `logically_deleted=true`
- Never run `supabase start` or `supabase db reset` (existing shared instance)
- Math module (`rh_math/`) must have zero LLM calls — pure math only
- Risk thresholds live in `.env` — never hard-code them
- All DB tables use `rht_` prefix in the `public` schema

---

## Architecture Overview

```
rh_math/           Pure math — zero LLM, zero DB. All signal computation.
agents/            Six agents — each owns one responsibility in the pipeline.
backtest/          Historical simulation: seeder, engine, comparison, learnings.
session/           Session lifecycle management.
workflow/          15-minute pipeline orchestration.
supabase/          SQL migrations — applied once, never reset.
memory/            Persistent learnings.md and instructions.md (agent memory).
dashboard/         HTML dashboard for viewing trades and P&L.
tests/             Pytest suite — run with `uv run pytest`.
```

---

## Pipeline Execution Order

Each 15-minute cycle runs agents in this order:

1. **DataCollector** — fetch macro data (yields, debt, VIX, congress trades)
2. **InfoGathering** — fetch OHLCV prices from yfinance for watchlist tickers
3. **Watchlist** — evaluate each ticker with multi-strategy analysis; remove failing ones
4. **Monitor** — generate pending trade suggestions for watchlist tickers
5. **Arbitrator** — evaluate risk; approve or block each pending trade
6. **Progress** — compute P&L, taxes, goal progress; snapshot to DB

```bash
# Manual full cycle
uv run python -m agents.data_collector
uv run python -m agents.info_gathering
uv run python -m agents.watchlist
uv run python -m agents.monitor
uv run python -m agents.arbitrator
uv run python -m agents.progress
```

---

## Agents

### `agents/data_collector.py` — DataCollector
**Responsibility:** Collect macroeconomic and government data. Makes NO trading decisions.
**Writes to:** `rht_macro_data`
**Run cadence:** Once per pipeline cycle.

Data sources:
- Treasury yields: yfinance `^IRX` (≈2y), `^TNX` (10y), `^TYX` (30y); yields divided by 100 for decimal
- National debt: `fiscaldata.treasury.gov/api/v1/accounting/od/debt_to_penny` — field `tot_pub_debt_out_amt`; GDP hardcoded at ~$28.2T (update annually)
- VIX: yfinance `^VIX`
- Fed funds rate: Federal Reserve H.15 XML `https://www.federalreserve.gov/releases/h15/current/h15.xml`, series `RIFSPFF_N.WW`; fallback yfinance `^FED`
- Congress trades: `housestockwatcher.com/api/all-transactions` (House); fallback `senatestockwatcher.com/api/all-transactions` (Senate). Last 30 days only. No API key required.

**New requirements go here if:** adding macro data sources, changing collection frequency, adding new government data feeds.

---

### `agents/info_gathering.py` — InfoGathering
**Responsibility:** Fetch price snapshots (OHLCV) for all watchlist tickers and SPY. Writes to `rht_market_snapshots`.
**No trading decisions.** Data provider only.
**Run cadence:** Once per pipeline cycle.

**New requirements go here if:** changing price data provider, adding new ticker types (ETFs, futures), changing snapshot frequency.

---

### `agents/watchlist.py` — Watchlist
**Responsibility:** Maintain the list of tickers under active monitoring. Evaluates each ticker using multi-strategy analysis and removes tickers that no longer meet the criteria.

**Removal criteria (any one triggers removal):**
- `watchlist_score < 0.25` (watchlist_score is conviction-weighted BUY fraction across strategies)
- 2+ strategies vote SELL with 0 strategies voting BUY
- 5+ arbitrator blocks for this ticker this session

**Uses:** `rh_math.strategies.evaluate()` → `MultiStrategyBundle`
**Writes to:** `rht_watchlist` (signal_score updates + removed_at/remove_reason), `rht_agent_memory` (strategy breakdown per cycle)

**New requirements go here if:** changing add/remove thresholds, adding new watchlist sources, changing how tickers are nominated for the watchlist.

---

### `agents/monitor.py` — Monitor
**Responsibility:** Generate trade suggestions (pending_review) for all active watchlist tickers. Decides BUY/SELL/HOLD based on multi-strategy consensus.

**Trade generation rules:**
- BUY: `dominant_action == "BUY"` AND `buy_count >= 1` AND `avg_buy_conviction >= 0.3`
- SELL: `dominant_action == "SELL"` AND `sell_count >= 1`
- HOLD: everything else → no trade written

Trade record includes all strategy verdicts in `signal_scores` JSONB for arbitrator and dashboard use. The `rationale` field names the dominant strategy and conviction.

**Uses:** `rh_math.strategies.evaluate()` → `MultiStrategyBundle`
**Writes to:** `rht_mock_trades` (status: `pending_review`)

**New requirements go here if:** changing trade generation thresholds, adding position sizing logic, supporting options/ETFs, adding time-of-day filters.

---

### `agents/arbitrator.py` — Arbitrator
**Responsibility:** Risk gate. Reviews pending trades and approves or blocks each one. The only agent that changes trade status from `pending_review` to `approved` or `blocked`.

**Block conditions (in priority order):**
1. Session drawdown exceeds `RISK_MAX_DRAWDOWN_PCT` → block ALL trades
2. Weekly approved trades >= `MAX_TRADES_PER_WEEK` → block new approvals
3. `AVOID_DAY_TRADING=true` and ticker already has opposing trade today → block
4. `beta × position_pct > RISK_VOL_CEILING × 0.1` → BLOCKED risk label
5. `Sharpe < RISK_MIN_SHARPE` → BLOCKED risk label
6. Risk label below `RISK_MIN_LABEL_TO_APPROVE` → block

**Risk labels:** LOW < MEDIUM < HIGH < BLOCKED
`RISK_MIN_LABEL_TO_APPROVE=HIGH` approves LOW, MEDIUM, HIGH; blocks BLOCKED.

**Config flags:** `AVOID_DAY_TRADING`, `MAX_TRADES_PER_WEEK`, `MIN_HOLD_DAYS`, `RISK_MAX_DRAWDOWN_PCT`, `RISK_MAX_PER_TRADE_PCT`, `RISK_VOL_CEILING`, `RISK_MIN_SHARPE`, `RISK_MIN_LABEL_TO_APPROVE`

**New requirements go here if:** adding new block conditions, changing risk label thresholds, implementing position limits, adding margin rules.

---

### `agents/progress.py` — Progress
**Responsibility:** Compute session P&L, capital gains tax estimates, and goal progress. Updates session balance. Writes progress snapshots.

**Tax estimation:**
- All mock trades are short-term (< 1 year by definition in simulation)
- `tax_estimate = max(0, pnl) × (TAX_SHORT_TERM_RATE + TAX_STATE_RATE)`
- Long-term rate (`TAX_LONG_TERM_RATE`) tracked separately for historical replay

**Goal tracking:**
- `pct_to_goal = current_balance / TARGET_BALANCE × 100`
- Default goal: $5,000 → $1,000,000 over 5 years (`TARGET_BALANCE=1000000`, `TARGET_YEARS=5`)

**Writes to:** `rht_sessions` (current_balance), `rht_progress_snapshots` (snapshot), `rht_agent_memory` (milestones)

**New requirements go here if:** changing tax treatment logic, adding after-tax return metrics, adding projection of time-to-goal at current rate, changing milestone thresholds.

---

## Math Module (`rh_math/`)

All math is pure Python/numpy. Zero LLM calls. Zero DB access. All functions are stateless.

### `rh_math/strategies.py` — Multi-Strategy Synthesis
**Entry point:** `evaluate(ticker, snapshots, all_snapshots?, market_snapshots?) -> MultiStrategyBundle`

Runs all applicable strategy modules and aggregates their verdicts. Each module is independent — they never share intermediate state.

**`StrategyVerdict` fields:** `strategy`, `action` (BUY/SELL/HOLD), `conviction` (0–1), `rationale`, `signals` (raw module output)

**`MultiStrategyBundle` fields:** `ticker`, `verdicts`, `buy_count`, `sell_count`, `hold_count`, `avg_buy_conviction`, `avg_sell_conviction`, `dominant_action`, `dominant_strategy`, `watchlist_score`

`watchlist_score = total_buy_conviction / total_conviction` (0–1, higher = more bullish consensus)

**Strategy modules applied (when data is sufficient):**
- `statistics` (≥5 prices): mean-reversion via z-score + Sharpe
- `calculus` (≥10 prices): momentum and acceleration (first/second derivative)
- `indicators` (≥26 prices): RSI, MACD, Bollinger Bands composite
- `linear_algebra` (≥3 tickers, ≥20 prices each): PCA eigenvector factor exposure

**New requirements go here if:** adding a new strategy module, changing strategy thresholds, changing how strategies are weighted in aggregation.

---

### `rh_math/statistics.py`
- `compute_statistics(snapshots)` → `{rolling_mean, rolling_std, z_score, beta, sharpe, correlation}`
  - Sharpe is annualized (daily × √252)
  - Beta default = variance proxy (compute_beta not called here — use strategies.py which passes market_snapshots)
- `compute_beta(ticker_snapshots, market_snapshots)` → `{beta, correlation}`
  - Proper beta: `cov(ticker_returns, market_returns) / var(market_returns)` vs SPY
  - Falls back to `{beta: 1.0, correlation: 0.0}` if < 5 data points

### `rh_math/calculus.py`
- `compute_calculus(snapshots)` → `{momentum, acceleration, inflection_detected, trend_label}`
  - momentum = first derivative of price (last 3-bar slope)
  - acceleration = second derivative
  - inflection_detected = momentum and acceleration have opposite signs

### `rh_math/indicators.py`
- `compute_rsi(prices, period=14)` — Wilder's smoothed RSI; returns 50.0 for flat series
- `compute_macd(prices, fast=12, slow=26, signal=9)` → `{macd_line, signal_line, histogram}`
- `compute_bollinger(prices, period=20, num_std=2.0)` → `{upper, middle, lower, bandwidth, pct_b}`
- `compute_indicators(prices)` → all above + `indicator_signal` ('bullish'/'bearish'/'neutral')
  - bullish: 2+ of (RSI<30, MACD hist>0, BB pct_b<0.2) agree

### `rh_math/linear_algebra.py`
- `compute_linear_algebra(ticker, all_snapshots)` → `{eigenvector_score, concentration_score, dominant_factor_variance_pct}`
  - PCA over price returns matrix; eigenvector_score = loading on PC1 for target ticker
  - Requires `MINIMUM_TICKERS = 3`

### `rh_math/signals.py`
- `compute(ticker, snapshots, all_snapshots?) -> SignalBundle` — legacy single-output signal
- Kept for backward compatibility. New code should use `rh_math.strategies.evaluate()`.

---

## Backtesting (`backtest/`)

### `backtest/seeder.py`
Seeds `rht_historical_data` from yfinance. Run once per ticker set.
```bash
uv run python -m backtest.seeder
```
Default tickers: AAPL, NVDA, TSLA, SPY, MSFT. Date range: 2023-01-01 to 2024-12-31 (2,510 rows seeded).

### `backtest/engine.py`
Replays history through the full signal pipeline and writes mock trades to a sandbox session.
- `BacktestEngine.run(name, tickers, start, end, starting_balance, strategy?) -> run_id`
- Strategy params: `buy_momentum_threshold`, `sell_momentum_threshold`, `risk_min_sharpe`

### `backtest/comparison.py`
Compares two or more backtest runs by final balance and Sharpe. Persists learnings to `rht_agent_memory`.
- `BacktestComparison.compare(run_ids, name) -> dict`
- Winner is stored in cross-session memory (session_id=NULL) so it survives resets.

---

## Database Tables

All tables use `rht_` prefix in `public` schema (PostgREST exposes public).

| Table | Owner | Purpose |
|---|---|---|
| `rht_sessions` | SessionManager | One row per trading session. Tracks balance, start/end. |
| `rht_mock_trades` | Monitor (write), Arbitrator (update) | All trade suggestions. Never hard-deleted. |
| `rht_market_snapshots` | InfoGathering | Latest OHLCV snapshot per ticker. |
| `rht_historical_data` | backtest/seeder | Full price history for backtesting. |
| `rht_watchlist` | Watchlist | Active tickers under monitoring per session. |
| `rht_agent_memory` | All agents | Cross-session learnings and postmortems. `session_id=NULL` = permanent. |
| `rht_macro_data` | DataCollector | Treasury yields, national debt, VIX, fed rate, congress trades. Append-only. |
| `rht_progress_snapshots` | Progress | P&L snapshots including tax estimates and goal progress. |
| `rht_backtest_runs` | BacktestEngine | Metadata for each backtest run. |
| `rht_backtest_trades` | BacktestEngine | Trade records from backtest replay. |

---

## Configuration (`.env`)

```
# Core
SUPABASE_URL=http://127.0.0.1:54321
SUPABASE_SERVICE_KEY=...

# Risk gates
RISK_MAX_DRAWDOWN_PCT=20         # Halt if session down this %
RISK_MAX_PER_TRADE_PCT=5         # Max % of balance per trade
RISK_VOL_CEILING=0.85            # beta × position_pct ceiling
RISK_MIN_SHARPE=0.5              # Block below this Sharpe
RISK_MIN_LABEL_TO_APPROVE=HIGH   # HIGH | MEDIUM | LOW

# Trading frequency / compliance
AVOID_DAY_TRADING=true           # Block same-day round trips
MAX_TRADES_PER_WEEK=10           # Weekly approved trade cap
MIN_HOLD_DAYS=1                  # Minimum hold period

# Capital gains taxes
TAX_SHORT_TERM_RATE=0.37         # Federal ordinary income rate
TAX_LONG_TERM_RATE=0.20          # Federal preferential rate (≥1 year)
TAX_STATE_RATE=0.05              # State additive rate

# $1M goal
TARGET_BALANCE=1000000.00
TARGET_YEARS=5

# Robinhood (always false)
ROBINHOOD_ENABLED=false
```

---

## Running Tests

```bash
uv run pytest                    # Full suite
uv run pytest tests/test_math/   # Math module only
uv run pytest -q                 # Quiet output
```

Test count: 88 as of this branch (22 strategies + 66 from prior modules).

---

## Resetting a Session

```bash
uv run python -m scripts.reset [--balance 5000] [--clear-watchlist]
```

Logically deletes old trades (`logically_deleted=true`). Cross-session memories (`session_id=NULL`) survive.
