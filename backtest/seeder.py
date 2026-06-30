"""
Fetches historical OHLCV + news data and stores it in rht_historical_data.
Run once per ticker/date range to seed the replay database.
Uses yfinance for OHLCV and a lightweight news sentiment stub (real implementation
hooks into last30days-skill when API keys are configured).
"""
import os
import json
from datetime import date, timedelta
from dotenv import load_dotenv
import yfinance as yf
from supabase import create_client


def seed_historical(
    tickers: list[str],
    start: date,
    end: date,
    client=None,
    overwrite: bool = False,
) -> dict[str, int]:
    """
    Fetch and store daily OHLCV for each ticker between start and end (inclusive).
    Returns {ticker: rows_written}.
    """
    if client is None:
        load_dotenv()
        client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    results = {}
    for ticker in tickers:
        rows_written = _seed_ticker(client, ticker, start, end, overwrite)
        results[ticker] = rows_written
        print(f"  {ticker}: {rows_written} rows written")

    return results


def _seed_ticker(client, ticker: str, start: date, end: date, overwrite: bool) -> int:
    try:
        df = yf.download(
            ticker,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            auto_adjust=True,
            progress=False,
        )
    except Exception as e:
        print(f"  {ticker}: yfinance error — {e}")
        return 0

    if df.empty:
        return 0

    written = 0
    for idx, row in df.iterrows():
        trade_date = idx.date() if hasattr(idx, "date") else idx

        # Skip if already exists and not overwriting
        if not overwrite:
            existing = (
                client.table("rht_historical_data")
                .select("id")
                .eq("ticker", ticker)
                .eq("date", trade_date.isoformat())
                .limit(1)
                .execute()
            )
            if existing.data:
                continue

        # Safely extract scalar values from potentially multi-level columns
        def _get(col):
            try:
                val = row[col]
                if hasattr(val, '__len__') and not isinstance(val, str):
                    val = float(val.iloc[0]) if hasattr(val, 'iloc') else float(list(val)[0])
                return float(val)
            except Exception:
                return None

        close_val = _get("Close")
        if close_val is None:
            continue

        record = {
            "ticker": ticker,
            "date": trade_date.isoformat(),
            "open": _get("Open"),
            "high": _get("High"),
            "low": _get("Low"),
            "close": close_val,
            "volume": int(_get("Volume") or 0),
            "news": json.dumps(_stub_news(ticker, trade_date)),
            "macro": json.dumps(_stub_macro(trade_date)),
        }

        if overwrite:
            client.table("rht_historical_data").upsert(record, on_conflict="ticker,date").execute()
        else:
            client.table("rht_historical_data").insert(record).execute()

        written += 1

    return written


def _stub_news(ticker: str, trade_date: date) -> list[dict]:
    """
    Placeholder news stub — returns neutral sentiment.
    Real implementation fetches from last30days-skill (Reddit/X/YouTube/HN).
    Replace with actual API calls when keys are configured.
    """
    return [
        {
            "headline": f"{ticker} market activity on {trade_date.isoformat()}",
            "source": "stub",
            "sentiment_score": 0.5,
            "published_at": trade_date.isoformat(),
        }
    ]


def _stub_macro(trade_date: date) -> dict:
    """Stub macro context. Replace with VIX/fed_rate fetches for production."""
    return {
        "vix": None,
        "fed_rate": None,
        "date": trade_date.isoformat(),
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Seed historical data for backtesting")
    parser.add_argument("--tickers", nargs="+", default=["AAPL", "NVDA", "MSFT", "TSLA", "SPY"])
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()

    print(f"Seeding {args.tickers} from {args.start} to {args.end}...")
    results = seed_historical(
        tickers=args.tickers,
        start=date.fromisoformat(args.start),
        end=date.fromisoformat(args.end),
        overwrite=args.overwrite,
    )
    total = sum(results.values())
    print(f"\nDone. Total rows written: {total}")
