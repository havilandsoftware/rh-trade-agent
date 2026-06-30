"""Shared utilities for rh_math modules. No LLM calls, no DB access."""
from __future__ import annotations

import numpy as np
from .models import MarketSnapshot


def get_prices(snapshots: list[MarketSnapshot]) -> list[float]:
    """Extract price series from snapshots, oldest-first. Returns [] if no data."""
    if not snapshots:
        return []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        return [float(e["price"]) for e in latest.price_history]
    return [float(s.price) for s in sorted(snapshots, key=lambda s: s.ts)]


def get_prices_and_volumes(snapshots: list[MarketSnapshot]) -> tuple[list[float], list[int]]:
    """Extract (prices, volumes) from snapshots, oldest-first."""
    if not snapshots:
        return [], []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        prices = [float(e["price"]) for e in latest.price_history]
        volumes = [int(e.get("volume", 0)) for e in latest.price_history]
        return prices, volumes
    sorted_s = sorted(snapshots, key=lambda s: s.ts)
    return [float(s.price) for s in sorted_s], [int(s.volume) for s in sorted_s]


def safe_returns(prices: list[float]) -> np.ndarray:
    """Compute percentage returns, guarding against zero prices."""
    arr = np.array(prices, dtype=float)
    denom = arr[:-1]
    mask = denom != 0
    ret = np.where(mask, np.diff(arr) / np.where(mask, denom, 1.0), 0.0)
    return ret
