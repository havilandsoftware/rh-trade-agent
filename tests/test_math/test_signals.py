import pytest
from rh_math.models import MarketSnapshot, SignalBundle
from rh_math.signals import compute
from datetime import datetime, timezone


def _snapshots(ticker: str, prices: list[float]) -> list[MarketSnapshot]:
    history = [{"ts": f"2026-01-{i+1:02d}", "price": p, "volume": 1_000_000}
               for i, p in enumerate(prices)]
    return [
        MarketSnapshot(
            ticker=ticker,
            ts=datetime(2026, 1, len(prices), tzinfo=timezone.utc),
            price=prices[-1],
            volume=1_000_000,
            price_history=history,
            sentiment={"reddit_score": 0.7, "x_score": 0.6, "summary": "bullish"},
            macro=None,
        )
    ]


def test_returns_signal_bundle():
    snaps = _snapshots("NVDA", [100.0 + i * 0.5 for i in range(20)])
    result = compute("NVDA", snaps)
    assert isinstance(result, SignalBundle)


def test_data_quality_full_with_20_days_and_3_tickers():
    snaps = _snapshots("NVDA", [100.0 + i * 0.5 for i in range(20)])
    all_snaps = {
        "NVDA": snaps,
        "AAPL": _snapshots("AAPL", [180.0 + i * 0.3 for i in range(20)]),
        "MSFT": _snapshots("MSFT", [300.0 + i * 0.4 for i in range(20)]),
    }
    result = compute("NVDA", snaps, all_snaps)
    assert result.data_quality == "full"
    assert "linear_algebra" in result.applied_modules


def test_data_quality_partial_with_10_days():
    snaps = _snapshots("AAPL", [180.0 + i * 0.3 for i in range(10)])
    result = compute("AAPL", snaps)
    assert result.data_quality == "partial"
    assert "calculus" in result.applied_modules
    assert "linear_algebra" not in result.applied_modules


def test_data_quality_insufficient_with_4_days():
    snaps = _snapshots("TEST", [100.0, 101.0, 99.0, 102.0])
    result = compute("TEST", snaps)
    assert result.data_quality == "insufficient"
    assert result.applied_modules == []


def test_sentiment_score_uses_snapshot_sentiment():
    snaps = _snapshots("NVDA", [100.0 + i * 0.5 for i in range(10)])
    result = compute("NVDA", snaps)
    # sentiment_score should reflect the 0.7/0.6 scores in the fixture
    assert result.sentiment_score > 0.5


def test_scores_in_valid_range():
    snaps = _snapshots("NVDA", [100.0 + i * 0.5 for i in range(20)])
    result = compute("NVDA", snaps)
    assert 0.0 <= result.momentum_score <= 1.0
    assert 0.0 <= result.volatility_score <= 1.0
    assert 0.0 <= result.sentiment_score <= 1.0
    assert -1.0 <= result.market_correlation <= 1.0
