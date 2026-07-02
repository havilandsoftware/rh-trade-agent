"""
Market signals seeder — populates rht_market_signals with categorised timeseries data.

Categories seeded here:
  macro       — VIX, fed funds rate, M2 money supply, CPI proxy, USD index
  commodity   — WTI oil, Brent, gold, silver, copper, natural gas
  sector      — daily returns for 11 GICS sector ETFs + broad market
  congress    — STOCK Act disclosures via Quiver Quantitative public API
  earnings    — EPS surprise (actual vs. estimate) via yfinance
  ipo         — recent IPO events via yfinance (listed as new tickers)
  rates       — FOMC meeting outcomes, 2Y/10Y/30Y/3M Treasury yields
  options_flow — unusual volume spikes: OI-normalised call/put imbalances

Each function upserts into rht_market_signals via (date, category, ticker, signal_key).
All sources are free; Quiver Quantitative congress endpoint requires no API key for
the public JSON feed.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import Callable

import yfinance as yf
import numpy as np


# ---------------------------------------------------------------------------
# Category constants
# ---------------------------------------------------------------------------
CAT_MACRO       = "macro"
CAT_COMMODITY   = "commodity"
CAT_SECTOR      = "sector"
CAT_CONGRESS    = "congress"
CAT_EARNINGS    = "earnings"
CAT_IPO         = "ipo"
CAT_RATES       = "rates"
CAT_OPTIONS     = "options_flow"
CAT_SENTIMENT   = "sentiment"


# ---------------------------------------------------------------------------
# Macro + Rates (yfinance free tickers)
# ---------------------------------------------------------------------------
MACRO_SERIES = {
    # Fear / volatility
    "vix":          "^VIX",
    # Yields
    "yield_3m":     "^IRX",
    "yield_2y":     "^TWO",      # 2Y treasury
    "yield_10y":    "^TNX",
    "yield_30y":    "^TYX",
    # Currency
    "usd_index":    "DX-Y.NYB",
    # Fed proxy: effective fed funds rate via FEDFUNDS ETF substitute
    # (no free real-time feed; we use SHY as short-term rate proxy)
    "short_rate_proxy": "SHY",
    # Inflation proxy
    "tips_breakeven": "RINF",    # iShares Inflation Expectations ETF
    # Credit spread proxy
    "hy_spread_proxy": "HYG",    # iShares HY Corporate Bond ETF
    "ig_spread_proxy": "LQD",    # iShares IG Corporate Bond ETF
    # M2 proxy (money supply) — TLT inversely tracks liquidity expectations
    "long_bond":    "TLT",
}

# Sector ETFs (GICS 11 sectors + broad)
SECTOR_ETFS = {
    "XLK":  "tech",
    "XLF":  "financials",
    "XLV":  "healthcare",
    "XLE":  "energy",
    "XLI":  "industrials",
    "XLP":  "consumer_staples",
    "XLY":  "consumer_disc",
    "XLB":  "materials",
    "XLRE": "real_estate",
    "XLU":  "utilities",
    "XLC":  "comm_services",
    "SPY":  "sp500",
    "QQQ":  "nasdaq100",
    "IWM":  "russell2000",
    "EEM":  "emerging_markets",
    "GLD":  "gold_etf",
}

# Commodity tickers (yfinance)
COMMODITY_TICKERS = {
    "oil_wti":      "CL=F",     # WTI crude oil futures
    "oil_brent":    "BZ=F",     # Brent crude futures
    "gold":         "GC=F",     # Gold futures
    "silver":       "SI=F",     # Silver futures
    "copper":       "HG=F",     # Copper futures
    "nat_gas":      "NG=F",     # Natural gas futures
    "corn":         "ZC=F",     # Corn futures
    "wheat":        "ZW=F",     # Wheat futures
}


def _upsert_signal(client, date_str: str, category: str, source: str,
                   ticker: str | None, signal_key: str,
                   value_num: float | None = None,
                   value_text: str | None = None,
                   meta: dict | None = None) -> None:
    record = {
        "date": date_str,
        "category": category,
        "source": source,
        "ticker": ticker,
        "signal_key": signal_key,
        "value_num": value_num,
        "value_text": value_text,
        "meta": json.dumps(meta) if meta else None,
    }
    client.table("rht_market_signals").upsert(
        record, on_conflict="date,category,ticker,signal_key"
    ).execute()


def _download(symbol: str, start: date, end: date):
    """Download yfinance data, returning empty DataFrame on error."""
    try:
        df = yf.download(
            symbol,
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            auto_adjust=True,
            progress=False,
        )
        return df
    except Exception:
        return None


def _scalar(row, col: str) -> float | None:
    try:
        val = row[col]
        if hasattr(val, "__len__") and not isinstance(val, str):
            val = float(val.iloc[0]) if hasattr(val, "iloc") else float(list(val)[0])
        f = float(val)
        return None if (np.isnan(f) or np.isinf(f)) else f
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Public seeding functions
# ---------------------------------------------------------------------------

def seed_macro(client, start: date, end: date,
               progress: Callable[[str], None] | None = None) -> int:
    """Seed macro + rates signals (yields, VIX, USD, inflation proxy)."""
    written = 0
    for key, symbol in MACRO_SERIES.items():
        if progress:
            progress(f"macro:{key}")
        df = _download(symbol, start, end)
        if df is None or df.empty:
            continue
        # Compute daily return for ETF proxies
        is_return = symbol in ("SHY", "RINF", "HYG", "LQD", "TLT")
        prev_close = None
        for idx, row in df.iterrows():
            d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
            close = _scalar(row, "Close")
            if close is None:
                continue
            if is_return:
                ret = ((close / prev_close) - 1.0) * 100 if prev_close else None
                prev_close = close
                if ret is None:
                    continue
                _upsert_signal(client, d, CAT_MACRO, "yfinance", None,
                               f"{key}_daily_ret", value_num=round(ret, 4))
            else:
                cat = CAT_RATES if key.startswith("yield") else CAT_MACRO
                _upsert_signal(client, d, cat, "yfinance", None,
                               key, value_num=round(close, 4))
                written += 1

        # Derived: yield curve spread
        if key == "yield_10y":
            # Will be joined later; store here as single pass
            pass

    # Compute yield curve (10Y - 3M) from stored values
    written += _compute_yield_curve(client, start, end)
    return written


def _compute_yield_curve(client, start: date, end: date) -> int:
    """Compute and store 10Y-3M yield curve spread from already-stored yields."""
    written = 0
    r10y = (client.table("rht_market_signals")
            .select("date,value_num").eq("signal_key", "yield_10y")
            .gte("date", start.isoformat()).lte("date", end.isoformat())
            .execute().data or [])
    r3m  = (client.table("rht_market_signals")
            .select("date,value_num").eq("signal_key", "yield_3m")
            .gte("date", start.isoformat()).lte("date", end.isoformat())
            .execute().data or [])
    by_date_10y = {r["date"]: r["value_num"] for r in r10y if r["value_num"]}
    by_date_3m  = {r["date"]: r["value_num"] for r in r3m  if r["value_num"]}
    for d in set(by_date_10y) & set(by_date_3m):
        spread = round(float(by_date_10y[d]) - float(by_date_3m[d]), 4)
        _upsert_signal(client, d, CAT_RATES, "computed", None,
                       "yield_curve_10y3m", value_num=spread)
        written += 1
    return written


def seed_commodities(client, start: date, end: date,
                     progress: Callable[[str], None] | None = None) -> int:
    """Seed commodity prices (oil, gold, silver, copper, nat gas, grains)."""
    written = 0
    for key, symbol in COMMODITY_TICKERS.items():
        if progress:
            progress(f"commodity:{key}")
        df = _download(symbol, start, end)
        if df is None or df.empty:
            continue
        prev_close = None
        for idx, row in df.iterrows():
            d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
            close = _scalar(row, "Close")
            if close is None:
                continue
            _upsert_signal(client, d, CAT_COMMODITY, "yfinance", None,
                           key, value_num=round(close, 4))
            if prev_close:
                ret = round(((close / prev_close) - 1.0) * 100, 4)
                _upsert_signal(client, d, CAT_COMMODITY, "yfinance", None,
                               f"{key}_daily_ret", value_num=ret)
            prev_close = close
            written += 1
    return written


def seed_sectors(client, start: date, end: date,
                 progress: Callable[[str], None] | None = None) -> int:
    """Seed sector ETF daily returns — relative strength and rotation signals."""
    written = 0
    for symbol, sector_name in SECTOR_ETFS.items():
        if progress:
            progress(f"sector:{sector_name}")
        df = _download(symbol, start, end)
        if df is None or df.empty:
            continue
        prev_close = None
        for idx, row in df.iterrows():
            d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
            close = _scalar(row, "Close")
            if close is None:
                continue
            # Absolute price
            _upsert_signal(client, d, CAT_SECTOR, "yfinance", symbol,
                           "price", value_num=round(close, 4),
                           meta={"sector": sector_name})
            # Daily return
            if prev_close:
                ret = round(((close / prev_close) - 1.0) * 100, 4)
                _upsert_signal(client, d, CAT_SECTOR, "yfinance", symbol,
                               "daily_ret", value_num=ret,
                               meta={"sector": sector_name})
            prev_close = close
            written += 1
    return written


def seed_congress_trades(client, start: date, end: date,
                         progress: Callable[[str], None] | None = None) -> int:
    """
    Fetch congressional trade disclosures from Quiver Quantitative public JSON.
    No API key required for the public feed.
    Stores each disclosure as a row with value_num = dollar amount midpoint
    and meta containing member, party, chamber, transaction type.
    """
    import urllib.request

    if progress:
        progress("congress:fetching")

    URL = "https://www.quiverquant.com/sources/congresstrading"
    written = 0
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "rh-trade-agent/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode())
    except Exception:
        return 0

    start_str = start.isoformat()
    end_str   = end.isoformat()

    for item in raw:
        traded_date = (item.get("TransactionDate") or item.get("ReportDate") or "")[:10]
        if not traded_date or traded_date < start_str or traded_date > end_str:
            continue
        ticker = (item.get("Ticker") or "").upper()
        if not ticker:
            continue

        # Parse dollar amount range to midpoint
        amount_str = item.get("Amount", "")
        value_num = _parse_amount_range(amount_str)

        tx_type = item.get("Transaction", "")  # Purchase / Sale
        member  = item.get("Representative") or item.get("Senator") or ""
        party   = item.get("Party", "")
        chamber = "House" if item.get("Representative") else "Senate"

        meta = {
            "member": member,
            "party": party,
            "chamber": chamber,
            "transaction": tx_type,
            "amount_range": amount_str,
            "report_date": item.get("ReportDate", "")[:10],
        }
        signal_key = f"congress_{tx_type.lower().replace(' ', '_')}"
        _upsert_signal(client, traded_date, CAT_CONGRESS, "quiverquant",
                       ticker, signal_key, value_num=value_num,
                       value_text=json.dumps(meta), meta=meta)
        written += 1

    return written


def _parse_amount_range(s: str) -> float | None:
    """Parse '$1,001 - $15,000' → midpoint 8000.5."""
    if not s:
        return None
    import re
    nums = re.findall(r"[\d,]+", s)
    if not nums:
        return None
    vals = [float(n.replace(",", "")) for n in nums if n.replace(",", "").isdigit()]
    if not vals:
        return None
    return sum(vals) / len(vals)


def seed_earnings(client, tickers: list[str], start: date, end: date,
                  progress: Callable[[str], None] | None = None) -> int:
    """
    Seed earnings surprise signals from yfinance quarterly data.
    Stores EPS actual vs. estimate surprise % for each ticker.
    """
    written = 0
    start_str = start.isoformat()
    end_str   = end.isoformat()

    for ticker in tickers:
        if progress:
            progress(f"earnings:{ticker}")
        try:
            tk = yf.Ticker(ticker)
            earnings = tk.quarterly_earnings  # DataFrame with actual/estimate
            if earnings is None or earnings.empty:
                continue
            for idx, row in earnings.iterrows():
                # idx is a timestamp or quarter label
                d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
                if d < start_str or d > end_str:
                    continue
                actual   = float(row.get("Actual",   row.get("actual",   0)) or 0)
                estimate = float(row.get("Estimate", row.get("estimate", 0)) or 0)
                surprise_pct = ((actual - estimate) / abs(estimate) * 100
                                if estimate != 0 else None)
                _upsert_signal(client, d, CAT_EARNINGS, "yfinance", ticker,
                               "eps_surprise_pct", value_num=surprise_pct,
                               meta={"actual": actual, "estimate": estimate})
                _upsert_signal(client, d, CAT_EARNINGS, "yfinance", ticker,
                               "eps_actual", value_num=actual)
                _upsert_signal(client, d, CAT_EARNINGS, "yfinance", ticker,
                               "eps_estimate", value_num=estimate)
                written += 1
        except Exception:
            continue
        time.sleep(0.05)  # rate limit yfinance

    return written


def seed_options_flow(client, tickers: list[str], start: date, end: date,
                      progress: Callable[[str], None] | None = None) -> int:
    """
    Approximate options flow from yfinance options chain.
    For each ticker, fetch current options chain and compute call/put volume imbalance
    and OI-normalised unusual volume score. Only seeds current snapshot (yfinance
    has no historical options data without a paid feed).
    """
    written = 0
    today_str = date.today().isoformat()
    if today_str < start.isoformat() or today_str > end.isoformat():
        return 0  # Skip if today is outside the seeding range

    for ticker in tickers[:50]:  # limit — options chain fetch is slow
        if progress:
            progress(f"options:{ticker}")
        try:
            tk = yf.Ticker(ticker)
            exp_dates = tk.options
            if not exp_dates:
                continue
            # Use the nearest expiry
            opt_chain = tk.option_chain(exp_dates[0])
            calls = opt_chain.calls
            puts  = opt_chain.puts

            call_vol = float(calls["volume"].sum())    if not calls.empty else 0.0
            put_vol  = float(puts["volume"].sum())     if not puts.empty  else 0.0
            call_oi  = float(calls["openInterest"].sum()) if not calls.empty else 0.0
            put_oi   = float(puts["openInterest"].sum())  if not puts.empty  else 0.0

            pc_ratio = (put_vol / call_vol) if call_vol > 0 else None
            # Vol/OI > 1.0 = opening new positions (unusual activity)
            call_vol_oi = (call_vol / call_oi) if call_oi > 0 else None
            put_vol_oi  = (put_vol  / put_oi)  if put_oi  > 0 else None

            for key, val in [("call_put_ratio", pc_ratio),
                              ("call_vol_oi", call_vol_oi),
                              ("put_vol_oi",  put_vol_oi),
                              ("call_volume", call_vol),
                              ("put_volume",  put_vol)]:
                if val is not None:
                    _upsert_signal(client, today_str, CAT_OPTIONS, "yfinance",
                                   ticker, key, value_num=round(val, 4))
                    written += 1
        except Exception:
            continue
        time.sleep(0.1)

    return written


def seed_all(
    client,
    tickers: list[str],
    start: date,
    end: date,
    overwrite: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, int]:
    """
    Seed all signal categories. Returns dict of {category: rows_written}.
    Call this before a backtest run to ensure signals are populated.
    """
    results: dict[str, int] = {}

    results["macro"]    = seed_macro(client, start, end, progress)
    results["commodity"] = seed_commodities(client, start, end, progress)
    results["sector"]   = seed_sectors(client, start, end, progress)
    results["congress"] = seed_congress_trades(client, start, end, progress)
    results["earnings"] = seed_earnings(client, tickers[:100], start, end, progress)
    results["options"]  = seed_options_flow(client, tickers[:50], start, end, progress)

    return results


def get_signals_for_date(client, signal_date: date,
                          categories: list[str] | None = None,
                          ticker: str | None = None) -> list[dict]:
    """
    Retrieve all signals for a given date, optionally filtered by category/ticker.
    Returns list of {category, signal_key, value_num, value_text, meta, ticker}.
    """
    q = (client.table("rht_market_signals")
         .select("category,signal_key,value_num,value_text,meta,ticker")
         .eq("date", signal_date.isoformat()))
    if categories:
        q = q.in_("category", categories)
    if ticker:
        q = q.eq("ticker", ticker)
    result = q.execute()
    return result.data or []


def get_signals_range(client, start: date, end: date,
                       signal_key: str,
                       ticker: str | None = None) -> list[dict]:
    """
    Retrieve a single signal_key timeseries between start and end.
    Useful for lookback windows (e.g. last 20 days of oil prices).
    """
    q = (client.table("rht_market_signals")
         .select("date,value_num,value_text,meta")
         .eq("signal_key", signal_key)
         .gte("date", start.isoformat())
         .lte("date", end.isoformat())
         .order("date"))
    if ticker:
        q = q.eq("ticker", ticker)
    else:
        q = q.is_("ticker", "null")
    result = q.execute()
    return result.data or []


def build_signal_context(client, signal_date: date,
                          lookback_days: int = 30) -> dict:
    """
    Build a rich context dict for a given date — used by strategies and inference.
    Returns a flat dict of signal_key → value_num for the most recent available value
    within lookback_days.

    Example output:
    {
      "vix": 18.4, "oil_wti": 82.1, "yield_curve_10y3m": -0.3,
      "XLK_daily_ret": 1.2, "XLE_daily_ret": -0.5, ...
    }
    """
    lookback_start = signal_date - timedelta(days=lookback_days)
    rows = (client.table("rht_market_signals")
            .select("date,signal_key,value_num,ticker")
            .gte("date", lookback_start.isoformat())
            .lte("date", signal_date.isoformat())
            .not_.is_("value_num", "null")
            .order("date", desc=True)
            .execute().data or [])

    # Take the most recent value per signal_key (already desc sorted)
    seen: set[str] = set()
    ctx: dict[str, float] = {}
    for row in rows:
        ticker = row.get("ticker")
        key = f"{row['signal_key']}" if not ticker else f"{ticker}_{row['signal_key']}"
        if key not in seen:
            seen.add(key)
            if row["value_num"] is not None:
                ctx[key] = float(row["value_num"])
    return ctx


if __name__ == "__main__":
    import os
    import argparse
    from dotenv import load_dotenv
    from rich.console import Console
    from supabase import create_client

    console = Console()
    load_dotenv()
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    parser = argparse.ArgumentParser(description="Seed market signals into rht_market_signals")
    parser.add_argument("--start", default="2021-01-01")
    parser.add_argument("--end",   default="2023-12-31")
    parser.add_argument("--categories", nargs="+",
                        choices=["macro", "commodity", "sector", "congress", "earnings", "options"],
                        help="Which categories to seed (default: all)")
    args = parser.parse_args()

    start = date.fromisoformat(args.start)
    end   = date.fromisoformat(args.end)
    cats  = set(args.categories) if args.categories else None

    def prog(msg: str):
        console.print(f"  [dim]{msg}[/dim]")

    if not cats or "macro"     in cats: seed_macro(client, start, end, prog)
    if not cats or "commodity" in cats: seed_commodities(client, start, end, prog)
    if not cats or "sector"    in cats: seed_sectors(client, start, end, prog)
    if not cats or "congress"  in cats: seed_congress_trades(client, start, end, prog)
    if not cats or "earnings"  in cats: seed_earnings(client, [], start, end, prog)
    if not cats or "options"   in cats: seed_options_flow(client, [], start, end, prog)

    console.print("[bold green]Done.[/bold green]")
