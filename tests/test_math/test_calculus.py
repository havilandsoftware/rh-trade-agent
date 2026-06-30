import pytest
from rh_math.models import MarketSnapshot
from rh_math.calculus import compute_calculus
from datetime import datetime, timezone


def _snapshots(prices: list[float]) -> list[MarketSnapshot]:
    history = [{"ts": f"2026-01-{i+1:02d}", "price": p, "volume": 1_000_000 + i * 10_000}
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


def test_momentum_positive_for_uptrend():
    prices = [100.0 + i for i in range(10)]
    result = compute_calculus(_snapshots(prices))
    assert result["momentum"] > 0


def test_momentum_negative_for_downtrend():
    prices = [110.0 - i for i in range(10)]
    result = compute_calculus(_snapshots(prices))
    assert result["momentum"] < 0


def test_acceleration_positive_when_momentum_increasing():
    # accelerating uptrend: gaps widen
    prices = [100.0, 101.0, 102.5, 104.5, 107.0, 110.0, 113.5, 117.5, 122.0, 127.0]
    result = compute_calculus(_snapshots(prices))
    assert result["acceleration"] > 0


def test_inflection_detected_at_peak():
    # rises then falls
    prices = [100.0, 103.0, 106.0, 108.0, 109.0, 108.0, 106.0, 103.0, 100.0, 97.0]
    result = compute_calculus(_snapshots(prices))
    assert result["inflection_detected"] is True


def test_volume_roc_positive_when_volume_rising():
    prices = [100.0 + i for i in range(10)]
    result = compute_calculus(_snapshots(prices))
    assert result["volume_roc"] > 0


def test_insufficient_data_raises():
    prices = [100.0] * 9
    with pytest.raises(ValueError, match="minimum 10"):
        compute_calculus(_snapshots(prices))
