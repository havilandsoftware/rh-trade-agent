# rh-trade-agent

Autonomous Robinhood trading research agent with AI-driven backtesting, multi-strategy signal synthesis, and ML inference. Part of the **[PixelFuel](https://github.com/havilandsoftware/pixelfuel-claude)** platform.

> **ROBINHOOD_ENABLED=false** — all trades are simulated. No real orders are ever placed.

## Overview

`rh-trade-agent` runs a full backtesting simulator against historical market data, applying five concurrent mathematical strategies to generate buy/sell signals. It learns from each run, adapts its parameters between runs using ESCAPE/EXPLOIT/REVERT logic, and trains a gradient boosting inference model on accumulated trade history.

## Features

- **Multi-strategy signal synthesis** — statistics (z-score/Sharpe), calculus (momentum/acceleration), indicators (RSI/MACD/Bollinger), linear algebra (PCA factor exposure), and VADER sentiment
- **ML inference** — `HistGradientBoostingClassifier` trained on all completed runs, 25-feature vectors including macro, sentiment, and price context
- **Persistent learnings** — each run writes learnings to Supabase; subsequent runs load and build on them
- **Variance-driven exploration** — ESCAPE mode triggers random restarts when equity curves converge; EXPLOIT mode applies momentum-scaled nudges when improving
- **Russell 1000 universe** — ~1000 tickers across all sectors by default
- **Consolidated market signals** — `rht_market_signals` table stores macro, commodities, sector ETF returns, congressional trades, earnings surprises, and options flow by category
- **Browser UI** — live SSE dashboard with equity curves, position feed, and deletable learnings log (`--browser` flag)
- **10-100× speed** — warm cache bulk-loads all OHLCV + sentiment before each run, eliminating per-day DB queries

## Architecture

```
backtest/
  simulator.py      # Run orchestrator — adapts strategy between runs, manages learnings
  engine.py         # Day-by-day OHLCV replay engine
  seeder.py         # Historical data seeder (OHLCV + macro via yfinance)
  signals.py        # Consolidated market signals seeder (macro/commodities/sector/congress)
  sentiment.py      # VADER news sentiment fetcher and cache
  ui.py             # SSE browser UI server

rh_math/
  strategies.py     # Multi-strategy evaluator (runs all 5 strategies concurrently)
  statistics.py     # Z-score, Sharpe, beta
  calculus.py       # Momentum, acceleration, inflection detection
  indicators.py     # RSI, MACD, Bollinger Bands
  linear_algebra.py # PCA factor exposure, concentration score
  inference.py      # ML model training and inference
  config.py         # StrategyConfig — all tunable thresholds

agents/             # Live trading agents (monitor, watchlist, arbitrator, data_collector)
supabase/
  migrations/       # 9 migrations — full schema history
```

## Database Tables

| Table | Purpose |
|-------|---------|
| `rht_historical_data` | OHLCV + macro JSON per ticker per date |
| `rht_market_signals` | Consolidated timeseries: macro, commodities, sectors, congress, earnings, options |
| `rht_sentiment_cache` | VADER sentiment score per ticker per date |
| `rht_backtest_runs` | Run metadata, config, and aggregate stats |
| `rht_backtest_trades` | Individual simulated trades with signal scores |
| `rht_run_daily_snapshots` | Day-by-day portfolio value, VIX, yield curve per run |
| `rht_agent_memory` | Persistent learnings across sessions and runs |

## Market Signal Categories

`rht_market_signals` is a single queryable timeseries table. Each row has a `category`:

| Category | Contents |
|----------|---------|
| `macro` | VIX, USD index, inflation proxy, HY/IG spreads |
| `rates` | 2Y/10Y/30Y/3M Treasury yields, computed yield curve |
| `commodity` | WTI oil, Brent, gold, silver, copper, nat gas, grains |
| `sector` | 11 GICS sector ETF returns + QQQ/IWM/EEM |
| `congress` | STOCK Act trade disclosures (Quiver Quantitative) |
| `earnings` | EPS actual/estimate/surprise% per ticker |
| `options_flow` | Call/put volume, OI ratios, vol > OI spike detection |

## Quick Start

```bash
# Install dependencies
uv sync

# Seed historical data (OHLCV + macro + signals)
uv run python -m backtest.seeder --start 2021-01-01 --end 2023-12-31

# Run the simulator (terminal UI)
uv run python -m backtest.simulator --runs 10

# Run with live browser UI
uv run python -m backtest.simulator --runs 10 --browser

# Clear accumulated learnings and start fresh
uv run python -m backtest.simulator --runs 10 --clear-learnings

# Use a custom ticker subset
uv run python -m backtest.simulator --tickers AAPL NVDA MSFT TSLA SPY
```

## Environment Variables

```bash
SUPABASE_URL=http://localhost:54321
SUPABASE_KEY=<anon key>
SUPABASE_SERVICE_KEY=<service role key>
ROBINHOOD_ENABLED=false   # always false — no real trades
```

## Platform

Part of **[PixelFuel](https://github.com/havilandsoftware/pixelfuel-claude)** — the Haviland Software AI development toolkit.

**Organization:** [Haviland Software](https://github.com/havilandsoftware)
