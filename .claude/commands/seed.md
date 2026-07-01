# /seed — Seed historical OHLCV + macro data

Downloads historical price data and real macro indicators (VIX, Treasury yields, USD index)
from yfinance and stores them in `rht_historical_data` for backtesting.

```bash
# Default: AAPL NVDA MSFT TSLA SPY, 2020-2024
uv run python -m backtest.seeder

# Custom tickers and range
uv run python -m backtest.seeder --tickers AAPL NVDA SPY --start 2020-01-01 --end 2024-12-31

# Maximum depth (most tickers go back to 1993+)
uv run python -m backtest.seeder --tickers AAPL MSFT SPY --start 1993-01-01 --end 2024-12-31

# Overwrite existing rows
uv run python -m backtest.seeder --overwrite $ARGUMENTS
```
