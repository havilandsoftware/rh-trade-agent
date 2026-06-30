import pytest
import numpy as np
from rh_math.models import MarketSnapshot
from rh_math.statistics import compute_statistics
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


def test_beta_returns_float():
    prices = [100.0 + i * 0.5 for i in range(10)]
    result = compute_statistics(_snapshots(prices))
    assert isinstance(result["beta"], float)


def test_insufficient_data_raises():
    prices = [100.0, 101.0]  # fewer than 5
    with pytest.raises(ValueError, match="minimum 5"):
        compute_statistics(_snapshots(prices))
