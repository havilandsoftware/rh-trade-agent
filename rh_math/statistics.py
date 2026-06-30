import numpy as np
from .models import MarketSnapshot

MINIMUM_DAYS = 5


def compute_statistics(snapshots: list[MarketSnapshot]) -> dict:
    """
    Compute rolling statistics from price history.
    Requires minimum 5 days of history.
    Returns dict with keys: rolling_mean, rolling_std, z_score, beta, sharpe, correlation.
    """
    prices = _extract_prices(snapshots)
    if len(prices) < MINIMUM_DAYS:
        raise ValueError(f"compute_statistics requires minimum {MINIMUM_DAYS} price points, got {len(prices)}")

    prices_arr = np.array(prices, dtype=float)
    window = min(20, len(prices_arr))

    rolling_mean = float(np.mean(prices_arr[-window:]))
    rolling_std = float(np.std(prices_arr[-window:], ddof=1)) if len(prices_arr) > 1 else 0.0

    z_score = (prices_arr[-1] - rolling_mean) / rolling_std if rolling_std > 0 else 0.0

    returns = np.diff(prices_arr) / prices_arr[:-1]
    # Annualized Sharpe (daily returns × √252) for comparability with RISK_MIN_SHARPE
    daily_std = float(np.std(returns, ddof=1)) if len(returns) > 1 else 0.0
    sharpe = float(np.mean(returns) / daily_std * np.sqrt(252)) if daily_std > 0 else 0.0

    # Beta: approximated as variance ratio (no external SPY data in this call)
    # Full beta vs SPY is computed in signals.py when macro data is available
    beta = float(np.var(returns, ddof=1)) if len(returns) > 1 else 0.0

    return {
        "rolling_mean": rolling_mean,
        "rolling_std": rolling_std,
        "z_score": float(z_score),
        "beta": beta,
        "sharpe": sharpe,
        "correlation": 0.0,  # populated by signals.py when SPY data is available
    }


def _extract_prices(snapshots: list[MarketSnapshot]) -> list[float]:
    if not snapshots:
        return []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        return [entry["price"] for entry in latest.price_history]
    return [s.price for s in sorted(snapshots, key=lambda s: s.ts)]
