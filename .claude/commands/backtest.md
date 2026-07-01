# /backtest — Run live backtest with terminal UI

Runs the historical backtest engine with a live Rich terminal dashboard showing
the equity curve, trade log, strategy signals, and stats as each trading day replays.

## Quick start

```bash
# Run with default settings (AAPL NVDA MSFT TSLA SPY, 2022-2024, $5k balance)
uv run python -m backtest.run

# Seed real data first, then run
uv run python -m backtest.run --seed --start 2020-01-01 --end 2024-12-31

# Custom tickers and date range
uv run python -m backtest.run --tickers AAPL NVDA SPY --start 2023-01-01 --end 2024-06-30

# Tune strategy thresholds
uv run python -m backtest.run --min-sharpe 0.8 --min-buy-conviction 0.5 --risk-label MEDIUM
```

## Seed historical data only

```bash
# Seed OHLCV + real macro (VIX, 10Y yield, 3M yield, USD index) via yfinance
uv run python -m backtest.seeder --tickers AAPL NVDA MSFT TSLA SPY --start 2020-01-01 --end 2024-12-31

# Maximum historical depth (OHLCV only — news stubs throughout):
#   AAPL, MSFT  → 1980s
#   SPY, VIX    → 1993
#   NVDA        → 1999
#   TSLA        → 2010
uv run python -m backtest.seeder --tickers AAPL SPY --start 1993-01-01 --end 2024-12-31
```

## Strategy arguments

| Flag | Default | Description |
|------|---------|-------------|
| `--min-sharpe` | 0.5 | Annualized Sharpe threshold — trades below this are BLOCKED |
| `--max-drawdown` | 20 | Session drawdown % that halts all trading |
| `--min-buy-conviction` | 0.3 | Minimum conviction score from dominant strategy to BUY |
| `--risk-label` | HIGH | Minimum risk label to approve (LOW/MEDIUM/HIGH) |
| `--balance` | 5000 | Starting balance in dollars |

## What you'll see

The live dashboard shows:
- **Equity curve**: ASCII sparkline of balance history + current return %
- **Stats**: balance, peak, max drawdown, trade counts, approval rate
- **Trade log**: last 20 trades with date, ticker, action, strategy signals, risk label
- Status bar: current day being processed

## Data sources

All free, no API keys required:
- **OHLCV**: yfinance
- **VIX**: `^VIX` via yfinance (back to 1990)
- **10Y Treasury yield**: `^TNX` (back to 1990)
- **3M Treasury yield**: `^IRX` (back to 1990)
- **USD index**: `DX-Y.NYB` (back to 1990)
- **Yield curve**: computed as 10Y − 3M
- **News sentiment**: neutral stub (0.5) — no free historical news API exists

## Run this command

```bash
uv run python -m backtest.run $ARGUMENTS
```
