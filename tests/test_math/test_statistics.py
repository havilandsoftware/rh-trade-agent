import pytest
import numpy as np
from rh_math.models import MarketSnapshot
from rh_math.statistics import compute_statistics, compute_beta
from datetime import datetime, timezone


def _snapshots(prices: list[float]) -> list[MarketSnapshot]:
    history = [{"ts": f"2026-01-{i+1:02d}", "price": p, "volume": 1_000_000}
               for i, p in enumerate(prices)]
    return [
        MarketSnapshot(
            ticker="TEST",
            ts=datetime(2026, 1, len(prices), tzinfo=timezone.utc),
            price=prices[-1],
            volume=1_000_000,
            price_history=history,
            sentiment=None,
            macro=None,
        )
    ]


def test_z_score_positive_when_price_above_mean():
    # price series trending up, last price well above mean
    prices = [100.0] * 9 + [115.0]
    result = compute_statistics(_snapshots(prices))
    assert result["z_score"] > 0


def test_z_score_negative_when_price_below_mean():
    prices = [100.0] * 9 + [85.0]
    result = compute_statistics(_snapshots(prices))
    assert result["z_score"] < 0


def test_rolling_std_nonzero_for_varying_prices():
    prices = [100.0, 102.0, 98.0, 103.0, 97.0]
    result = compute_statistics(_snapshots(prices))
    assert result["rolling_std"] > 0


def test_sharpe_positive_for_uptrend():
    prices = [100.0 + i for i in range(10)]
    result = compute_statistics(_snapshots(prices))
    assert result["sharpe"] > 0


def test_beta_defaults_to_one():
    # Default beta is 1.0 (market neutral) until compute_beta overrides it
    prices = [100.0 + i * 0.5 for i in range(10)]
    result = compute_statistics(_snapshots(prices))
    assert result["beta"] == 1.0


def test_compute_beta_high_correlation():
    # Identical oscillating series → beta ≈ 1.0, correlation ≈ 1.0
    import math
    prices = [100.0 + 5.0 * math.sin(i * 0.7) for i in range(25)]
    ticker_snaps = _snapshots(prices)
    market_snaps = _snapshots(prices)
    result = compute_beta(ticker_snaps, market_snaps)
    assert abs(result["beta"] - 1.0) < 0.01
    assert abs(result["correlation"] - 1.0) < 0.01


def test_compute_beta_inverse_correlation():
    # Ticker oscillates opposite to market → negative beta, negative correlation
    import math
    up_prices = [100.0 + 5.0 * math.sin(i * 0.7) for i in range(25)]
    down_prices = [100.0 - 5.0 * math.sin(i * 0.7) for i in range(25)]
    ticker_snaps = _snapshots(down_prices)
    market_snaps = _snapshots(up_prices)
    result = compute_beta(ticker_snaps, market_snaps)
    assert result["beta"] < 0
    assert result["correlation"] < 0


def test_compute_beta_insufficient_data():
    # Fewer than 5 overlapping points → fallback to beta=1.0
    prices = [100.0, 101.0]
    result = compute_beta(_snapshots(prices), _snapshots(prices))
    assert result["beta"] == 1.0
    assert result["correlation"] == 0.0


def test_insufficient_data_raises():
    prices = [100.0, 101.0]  # fewer than 5
    with pytest.raises(ValueError, match="≥5 price points"):
        compute_statistics(_snapshots(prices))
