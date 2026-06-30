import numpy as np
from .models import MarketSnapshot
from .utils import get_prices, safe_returns

MINIMUM_DAYS = 5


def compute_statistics(snapshots: list[MarketSnapshot]) -> dict:
    """
    Compute rolling statistics from price history.
    Requires minimum 5 days of history.
    Returns: rolling_mean, rolling_std, z_score, beta (1.0 placeholder), sharpe, correlation.

    beta is always 1.0 here (market-neutral fallback). Use compute_beta() with SPY snapshots
    for the real covariance-based value.
    """
    prices = get_prices(snapshots)
    if len(prices) < MINIMUM_DAYS:
        raise ValueError(f"compute_statistics requires ≥{MINIMUM_DAYS} price points, got {len(prices)}")

    prices_arr = np.array(prices, dtype=float)
    window = min(20, len(prices_arr))

    rolling_mean = float(np.mean(prices_arr[-window:]))
    rolling_std = float(np.std(prices_arr[-window:], ddof=1)) if window > 1 else 0.0
    z_score = (prices_arr[-1] - rolling_mean) / rolling_std if rolling_std > 0 else 0.0

    returns = safe_returns(prices)
    daily_std = float(np.std(returns, ddof=1)) if len(returns) > 1 else 0.0
    # Annualized Sharpe (daily × √252) — comparable with RISK_MIN_SHARPE threshold
    sharpe = float(np.mean(returns) / daily_std * np.sqrt(252)) if daily_std > 0 else 0.0

    return {
        "rolling_mean": rolling_mean,
        "rolling_std": rolling_std,
        "z_score": float(z_score),
        "beta": 1.0,
        "sharpe": sharpe,
        "correlation": 0.0,
    }


def compute_beta(
    ticker_snapshots: list[MarketSnapshot],
    market_snapshots: list[MarketSnapshot],
) -> dict:
    """
    Proper beta: cov(ticker_returns, market_returns) / var(market_returns).
    Requires ≥5 overlapping price points. Falls back to {beta: 1.0, correlation: 0.0}.
    """
    ticker_prices = get_prices(ticker_snapshots)
    market_prices = get_prices(market_snapshots)

    min_len = min(len(ticker_prices), len(market_prices))
    if min_len < MINIMUM_DAYS:
        return {"beta": 1.0, "correlation": 0.0}

    t_ret = safe_returns(ticker_prices[-min_len:])
    m_ret = safe_returns(market_prices[-min_len:])

    if len(t_ret) < 2:
        return {"beta": 1.0, "correlation": 0.0}

    m_var = float(np.var(m_ret, ddof=1))
    if m_var == 0:
        return {"beta": 1.0, "correlation": 0.0}

    cov = float(np.cov(t_ret, m_ret)[0, 1])
    beta = cov / m_var

    t_std = float(np.std(t_ret, ddof=1))
    m_std = float(np.std(m_ret, ddof=1))
    correlation = cov / (t_std * m_std) if t_std > 0 and m_std > 0 else 0.0

    return {
        "beta": round(float(beta), 4),
        "correlation": round(float(np.clip(correlation, -1.0, 1.0)), 4),
    }


def _extract_prices(snapshots: list[MarketSnapshot]) -> list[float]:
    """Backward-compatible alias used by signals.py."""
    return get_prices(snapshots)
