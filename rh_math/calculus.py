import numpy as np
from .models import MarketSnapshot

MINIMUM_DAYS = 10


def compute_calculus(snapshots: list[MarketSnapshot]) -> dict:
    """
    Compute momentum (first derivative), acceleration (second derivative),
    volume rate-of-change, and inflection point detection.
    Requires minimum 10 days of history.
    """
    prices, volumes = _extract_series(snapshots)
    if len(prices) < MINIMUM_DAYS:
        raise ValueError(f"compute_calculus requires minimum {MINIMUM_DAYS} price points, got {len(prices)}")

    prices_arr = np.array(prices, dtype=float)
    volumes_arr = np.array(volumes, dtype=float)

    # First derivative: average of recent daily changes (momentum)
    returns = np.diff(prices_arr)
    momentum = float(np.mean(returns[-5:]))  # last 5 days average

    # Second derivative: change in momentum (acceleration)
    if len(returns) >= 3:
        second_deriv = np.diff(returns)
        acceleration = float(np.mean(second_deriv[-3:]))
    else:
        acceleration = 0.0

    # Inflection: momentum sign changed anywhere in the series
    # Check the whole returns array for a sign change (positive to negative or vice versa)
    inflection_detected = False
    if len(returns) >= 2:
        signs = np.sign(returns)
        inflection_detected = bool(np.any(np.diff(signs) != 0))

    # Volume rate of change: last vs prior period
    if len(volumes_arr) >= 2 and volumes_arr[-2] > 0:
        volume_roc = float((volumes_arr[-1] - volumes_arr[-2]) / volumes_arr[-2])
    else:
        volume_roc = 0.0

    return {
        "momentum": momentum,
        "acceleration": acceleration,
        "inflection_detected": inflection_detected,
        "volume_roc": volume_roc,
    }


def _extract_series(snapshots: list[MarketSnapshot]) -> tuple[list[float], list[float]]:
    if not snapshots:
        return [], []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        prices = [e["price"] for e in latest.price_history]
        volumes = [e.get("volume", 0) for e in latest.price_history]
        return prices, volumes
    sorted_s = sorted(snapshots, key=lambda s: s.ts)
    return [s.price for s in sorted_s], [s.volume for s in sorted_s]
