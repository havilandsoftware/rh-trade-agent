"""
Fetches historical OHLCV + real macro data and stores in rht_historical_data.

Data sources (all free via yfinance):
  - OHLCV:          yfinance (AAPL back to 1980, SPY to 1993, most liquid to 1990s)
  - VIX:            ^VIX — fear index, back to 1990
  - 10Y yield:      ^TNX — 10-year Treasury yield, back to 1990
  - 3M yield:       ^IRX — 3-month Treasury yield, back to 1990
  - USD index:      DX-Y.NYB — US Dollar index, back to 1990
  - Yield curve:    computed as ^TNX - ^IRX (inversion = recession signal)

News: yfinance only provides ~30 days of headlines, no historical news API is free.
      Sentiment is neutral-stubbed (0.5) — replace with Polygon.io/Alpaca if licensed.

Max recommended lookback by ticker:
  AAPL, MSFT   → 1980-12-12 / 1986-03-13
  SPY, ^VIX    → 1993-01-29 / 1990-01-02
  NVDA         → 1999-01-22
  TSLA         → 2010-06-29
  Most ETFs    → 2000-2004
"""
import os
import json
from datetime import date, timedelta
from dotenv import load_dotenv
import yfinance as yf
import numpy as np
from supabase import create_client


# Macro series fetched once and joined by date
MACRO_TICKERS = {
    "vix":         "^VIX",
    "yield_10y":   "^TNX",
    "yield_3m":    "^IRX",
    "usd_index":   "DX-Y.NYB",
}


def seed_historical(
    tickers: list[str],
    start: date,
    end: date,
    client=None,
    overwrite: bool = False,
    progress_callback=None,
) -> dict[str, int]:
    """
    Fetch and store daily OHLCV + real macro for each ticker.
    Also seeds rht_market_signals with macro/commodity/sector/congress data.
    Returns {ticker: rows_written}.
    progress_callback(ticker, done, total) called each row if provided.
    """
    if client is None:
        load_dotenv()
        client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    # Fetch macro series once for the whole date range (keyed by date string)
    macro_by_date = _fetch_macro(start, end)

    # Pre-seed sentiment cache for all tickers (one network fetch per ticker)
    from backtest.sentiment import seed_sentiment_for_range
    seed_sentiment_for_range(client, tickers, start, end, overwrite=overwrite)

    # Seed consolidated market signals (macro, commodity, sector, congress)
    try:
        from backtest.signals import seed_all as _seed_signals
        def sig_progress(msg: str):
            if progress_callback:
                progress_callback(f"[signals] {msg}", 0, 1)
        _seed_signals(client, tickers, start, end, overwrite=overwrite, progress=sig_progress)
    except Exception as e:
        pass  # signals seeding is best-effort; don't break OHLCV seeding

    results = {}
    for ticker in tickers:
        rows_written = _seed_ticker(client, ticker, start, end, overwrite, macro_by_date, progress_callback)
        results[ticker] = rows_written

    return results


def _fetch_macro(start: date, end: date) -> dict[str, dict]:
    """
    Download all macro series and return a dict of {date_str: {vix, yield_10y, ...}}.
    Dates without data inherit the most-recent prior value (forward-fill).
    """
    series: dict[str, dict] = {}  # date_str → macro values

    for field, symbol in MACRO_TICKERS.items():
        try:
            df = yf.download(
                symbol,
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),
                auto_adjust=True,
                progress=False,
            )
            if df.empty:
                continue
            for idx, row in df.iterrows():
                d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
                if d not in series:
                    series[d] = {}
                val = _scalar(row, "Close")
                if val is not None:
                    series[d][field] = round(val, 4)
        except Exception:
            pass  # macro series missing — fields will be None

    # Compute yield curve spread where both series available
    for d, m in series.items():
        if "yield_10y" in m and "yield_3m" in m:
            m["yield_curve"] = round(m["yield_10y"] - m["yield_3m"], 4)

    return series


def _seed_ticker(
    client,
    ticker: str,
    start: date,
    end: date,
    overwrite: bool,
    macro_by_date: dict,
    progress_callback,
) -> int:
    try:
        df = yf.download(
            ticker,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            auto_adjust=True,
            progress=False,
        )
    except Exception as e:
        return 0

    if df.empty:
        return 0

    rows = list(df.iterrows())
    total = len(rows)
    written = 0

    for i, (idx, row) in enumerate(rows):
        trade_date = idx.date() if hasattr(idx, "date") else idx
        date_str = trade_date.isoformat()

        if not overwrite:
            existing = (
                client.table("rht_historical_data")
                .select("id")
                .eq("ticker", ticker)
                .eq("date", date_str)
                .limit(1)
                .execute()
            )
            if existing.data:
                if progress_callback:
                    progress_callback(ticker, i + 1, total)
                continue

        close_val = _scalar(row, "Close")
        if close_val is None:
            continue

        from backtest.sentiment import get_sentiment_for_date
        sentiment_score = get_sentiment_for_date(client, ticker, trade_date)

        record = {
            "ticker": ticker,
            "date": date_str,
            "open": _scalar(row, "Open"),
            "high": _scalar(row, "High"),
            "low": _scalar(row, "Low"),
            "close": close_val,
            "volume": int(_scalar(row, "Volume") or 0),
            "news": json.dumps([{
                "headline": f"{ticker} — {date_str}",
                "source": "vader",
                "sentiment_score": sentiment_score,
                "published_at": date_str,
            }]),
            "macro": json.dumps(macro_by_date.get(date_str, {})),
        }

        if overwrite:
            client.table("rht_historical_data").upsert(record, on_conflict="ticker,date").execute()
        else:
            client.table("rht_historical_data").insert(record).execute()

        written += 1
        if progress_callback:
            progress_callback(ticker, i + 1, total)

    return written


def _scalar(row, col: str) -> float | None:
    """Extract a scalar float from a DataFrame row, handling multi-level columns."""
    try:
        val = row[col]
        if hasattr(val, "__len__") and not isinstance(val, str):
            val = float(val.iloc[0]) if hasattr(val, "iloc") else float(list(val)[0])
        f = float(val)
        return None if (np.isnan(f) or np.isinf(f)) else f
    except Exception:
        return None


if __name__ == "__main__":
    import argparse
    from rich.console import Console
    from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn, TimeRemainingColumn

    console = Console()
    parser = argparse.ArgumentParser(description="Seed historical OHLCV + macro data for backtesting")
    parser.add_argument("--tickers", nargs="+", default=["AAPL", "NVDA", "MSFT", "TSLA", "SPY"])
    parser.add_argument("--start", default="2020-01-01", help="Start date YYYY-MM-DD (AAPL back to 1980-12-12)")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--overwrite", action="store_true", help="Upsert existing rows")
    args = parser.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)

    console.print(f"\n[bold cyan]Seeding {args.tickers}[/bold cyan]  {args.start} → {args.end}")
    console.print("[dim]Fetching macro series (VIX, 10Y yield, 3M yield, USD index)...[/dim]")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:
        tasks = {t: progress.add_task(f"[cyan]{t}", total=None) for t in args.tickers}

        def cb(ticker, done, total):
            if tasks[ticker] is not None:
                progress.update(tasks[ticker], completed=done, total=total)

        results = seed_historical(
            tickers=args.tickers,
            start=start,
            end=end,
            overwrite=args.overwrite,
            progress_callback=cb,
        )

    total_rows = sum(results.values())
    console.print(f"\n[bold green]Done.[/bold green] {total_rows:,} rows written.")
    for t, n in results.items():
        console.print(f"  [cyan]{t}[/cyan]: {n:,} rows")
