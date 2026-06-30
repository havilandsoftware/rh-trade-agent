import pytest
from rh_math.models import MarketSnapshot
from rh_math.linear_algebra import compute_linear_algebra
from datetime import datetime, timezone


def _ticker_snapshots(ticker: str, prices: list[float]) -> list[MarketSnapshot]:
    history = [{"ts": f"2026-01-{i+1:02d}", "price": p, "volume": 1_000_000}
               for i, p in enumerate(prices)]
    return [
        MarketSnapshot(
            ticker=ticker,
            ts=datetime(2026, 1, len(prices), tzinfo=timezone.utc),
            price=prices[-1],
            volume=1_000_000,
            price_history=history,
            sentiment=None,
            macro=None,
        )
    ]


def _make_portfolio(n_days: int = 20) -> dict:
    return {
        "AAPL": _ticker_snapshots("AAPL", [150.0 + i * 0.3 for i in range(n_days)]),
        "NVDA": _ticker_snapshots("NVDA", [500.0 + i * 1.2 for i in range(n_days)]),
        "MSFT": _ticker_snapshots("MSFT", [300.0 + i * 0.5 for i in range(n_days)]),
    }


def test_returns_float_scores():
    result = compute_linear_algebra("AAPL", _make_portfolio())
    assert isinstance(result["eigenvector_score"], float)
    assert isinstance(result["concentration_score"], float)


def test_eigenvector_score_in_range():
    result = compute_linear_algebra("AAPL", _make_portfolio())
    assert 0.0 <= result["eigenvector_score"] <= 1.0


def test_concentration_score_in_range():
    result = compute_linear_algebra("AAPL", _make_portfolio())
    assert 0.0 <= result["concentration_score"] <= 1.0


def test_insufficient_tickers_raises():
    portfolio = {
        "AAPL": _ticker_snapshots("AAPL", [150.0 + i for i in range(20)]),
        "NVDA": _ticker_snapshots("NVDA", [500.0 + i for i in range(20)]),
    }
    with pytest.raises(ValueError, match="minimum 3 tickers"):
        compute_linear_algebra("AAPL", portfolio)


def test_insufficient_days_raises():
    portfolio = _make_portfolio(n_days=19)
    with pytest.raises(ValueError, match="minimum 20 days"):
        compute_linear_algebra("AAPL", portfolio)
