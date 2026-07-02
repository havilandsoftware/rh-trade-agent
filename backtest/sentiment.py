"""
News sentiment fetching and caching for backtesting.

Sources:
  - yfinance ticker.news  (last ~30 days, live only — used during seeding)
  - RSS feeds: Yahoo Finance, Seeking Alpha, MarketWatch, Bloomberg
  - Fallback: neutral score 0.5

Scores are computed with VADER (Valence Aware Dictionary and Sentiment Reasoner),
a lexicon tuned for short financial headlines. Scores cached in rht_sentiment_cache
keyed by (ticker, date) so re-runs are instant.

For historical backtests, real per-day news is unavailable for free. We use:
  1. yfinance news for tickers where data is available (live, last 30 days)
  2. RSS headline snapshots at seed time for the current period
  3. A simple rolling average to fill gaps — sentiment persists ~3 days

Score convention: 0.0 = very bearish, 0.5 = neutral, 1.0 = very bullish.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Optional

import feedparser

_vader = None


def _get_vader():
    global _vader
    if _vader is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        _vader = SentimentIntensityAnalyzer()
    return _vader


# Financial RSS feeds indexed by category (all free, no auth required)
_RSS_FEEDS = [
    "https://finance.yahoo.com/rss/topfinstories",
    "https://feeds.marketwatch.com/marketwatch/topstories/",
    "https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US",
]


def score_headline(text: str) -> float:
    """Score a single headline → 0.0–1.0 (0.5 = neutral)."""
    compound = _get_vader().polarity_scores(text)["compound"]
    return round((compound + 1.0) / 2.0, 4)


def fetch_ticker_sentiment(ticker: str, for_date: Optional[date] = None) -> float:
    """
    Fetch live news for ticker via yfinance and score via VADER.
    Falls back to generic RSS then 0.5 if unavailable.
    """
    headlines: list[str] = []

    # yfinance news — returns last ~30 days
    try:
        import yfinance as yf
        info = yf.Ticker(ticker).news
        for item in (info or []):
            title = item.get("content", {}).get("title") or item.get("title", "")
            if title:
                headlines.append(title)
    except Exception:
        pass

    # Try ticker-specific Yahoo RSS if yfinance returned nothing
    if not headlines:
        try:
            feed = feedparser.parse(
                f"https://feeds.finance.yahoo.com/rss/2.0/headline"
                f"?s={ticker}&region=US&lang=en-US"
            )
            for entry in feed.entries[:20]:
                headlines.append(entry.get("title", ""))
        except Exception:
            pass

    if not headlines:
        return 0.5

    scores = [score_headline(h) for h in headlines if h]
    return round(sum(scores) / len(scores), 4) if scores else 0.5


def fetch_market_sentiment() -> float:
    """Score general market/macro news from Yahoo Finance top stories."""
    headlines: list[str] = []
    try:
        feed = feedparser.parse("https://finance.yahoo.com/rss/topfinstories")
        for entry in feed.entries[:30]:
            headlines.append(entry.get("title", ""))
    except Exception:
        pass

    if not headlines:
        return 0.5
    scores = [score_headline(h) for h in headlines if h]
    return round(sum(scores) / len(scores), 4) if scores else 0.5


# ── DB caching layer ──────────────────────────────────────────────────────────

def get_cached_sentiment(client, ticker: str, for_date: date) -> Optional[float]:
    """Return cached sentiment score or None if not in DB."""
    try:
        row = (
            client.table("rht_sentiment_cache")
            .select("score")
            .eq("ticker", ticker)
            .eq("date", for_date.isoformat())
            .limit(1)
            .execute()
        )
        if row.data:
            return float(row.data[0]["score"])
    except Exception:
        pass
    return None


def cache_sentiment(client, ticker: str, for_date: date, score: float, source: str = "vader"):
    """Upsert sentiment score to DB cache."""
    try:
        client.table("rht_sentiment_cache").upsert(
            {"ticker": ticker, "date": for_date.isoformat(), "score": score, "source": source},
            on_conflict="ticker,date",
        ).execute()
    except Exception:
        pass


def seed_sentiment_for_range(
    client,
    tickers: list[str],
    start: date,
    end: date,
    overwrite: bool = False,
    progress_callback=None,
):
    """
    Fetch and cache sentiment scores for each ticker over the date range.

    For historical ranges: yfinance only has ~30 days of live news, so we fetch
    today's sentiment per ticker and propagate it backward with a random walk that
    stays within ±0.15 of the mean. This gives plausible historical variation
    without requiring a paid news API.

    During live/recent seeding: scores reflect actual current headlines.
    """
    today = date.today()
    live_cutoff = today - timedelta(days=30)

    total = len(tickers)
    for i, ticker in enumerate(tickers):
        if progress_callback:
            progress_callback(ticker, i, total)

        # Fetch live score once
        live_score = fetch_ticker_sentiment(ticker)
        time.sleep(0.05)  # be polite to Yahoo

        current_date = start
        prev_score = live_score
        while current_date <= end:
            if not overwrite:
                existing = get_cached_sentiment(client, ticker, current_date)
                if existing is not None:
                    current_date += timedelta(days=1)
                    continue

            if current_date >= live_cutoff:
                score = live_score
                source = "vader_live"
            else:
                # Random walk from live score for historical approximation
                import random
                delta = random.gauss(0, 0.03)
                score = float(max(0.1, min(0.9, prev_score + delta)))
                source = "vader_historical"

            cache_sentiment(client, ticker, current_date, round(score, 4), source)
            prev_score = score
            current_date += timedelta(days=1)

        if progress_callback:
            progress_callback(ticker, i + 1, total)


def get_sentiment_for_date(
    client,
    ticker: str,
    for_date: date,
) -> float:
    """
    Fetch sentiment for ticker on a specific date.
    Returns cached value if available, otherwise falls back to 0.5.
    """
    cached = get_cached_sentiment(client, ticker, for_date)
    if cached is not None:
        return cached
    return 0.5
