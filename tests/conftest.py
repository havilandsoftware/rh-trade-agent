"""Pytest configuration and shared fixtures for rh-trade-agent tests.

Note on package naming: The brief uses `from math.models import MarketSnapshot`,
but `math` conflicts with Python's stdlib math module. This project uses the
package name `rh_math` instead to avoid the collision.
"""
import sys
import pathlib
import pytest
from unittest.mock import MagicMock
from rh_math.models import MarketSnapshot
from datetime import datetime, timezone

# Ensure the repo root is on sys.path so `rh_math`, `scripts`, etc. are importable
# when running `uv run pytest` from any working directory.
_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _make_snapshot(ticker: str, price: float, day_offset: int = 0) -> dict:
    return {
        "ts": datetime(2026, 1, day_offset + 1, tzinfo=timezone.utc).isoformat(),
        "price": price,
        "volume": 1_000_000,
    }


@pytest.fixture
def sample_snapshots_20d():
    """20 days of NVDA price history with a mild uptrend."""
    prices = [100.0 + i * 0.5 for i in range(20)]
    return [
        MarketSnapshot(
            ticker="NVDA",
            ts=datetime(2026, 1, i + 1, tzinfo=timezone.utc),
            price=p,
            volume=1_000_000,
            price_history=[_make_snapshot("NVDA", p, i) for p in prices[: i + 1]],
            sentiment=None,
            macro=None,
        )
        for i, p in enumerate(prices)
    ]


@pytest.fixture
def sample_snapshots_5d():
    """5 days of AAPL price history — enough for statistics only."""
    prices = [180.0, 181.5, 179.0, 182.0, 183.5]
    return [
        MarketSnapshot(
            ticker="AAPL",
            ts=datetime(2026, 1, i + 1, tzinfo=timezone.utc),
            price=p,
            volume=500_000,
            price_history=[_make_snapshot("AAPL", p, j) for j, p in enumerate(prices[: i + 1])],
            sentiment=None,
            macro=None,
        )
        for i, p in enumerate(prices)
    ]


@pytest.fixture
def mock_supabase():
    client = MagicMock()
    client.table.return_value.select.return_value.execute.return_value.data = []
    client.table.return_value.insert.return_value.execute.return_value.data = [{"id": "test-uuid"}]
    client.table.return_value.update.return_value.eq.return_value.execute.return_value.data = []
    return client
