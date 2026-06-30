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

    # Beta placeholder — caller can override with compute_beta(ticker_snaps, market_snaps)
    # when market reference data (SPY) is available in all_snapshots.
    beta = 1.0  # default to market-neutral until proper covariance is computed

    return {
        "rolling_mean": rolling_mean,
        "rolling_std": rolling_std,
        "z_score": float(z_score),
        "beta": beta,
        "sharpe": sharpe,
        "correlation": 0.0,  # populated by compute_beta when SPY data is available
    }


def compute_beta(ticker_snapshots: list[MarketSnapshot], market_snapshots: list[MarketSnapshot]) -> dict:
    """
    Compute proper beta (cov(ticker, market) / var(market)) and correlation.
    Requires ≥5 overlapping price points in both series.
    Returns dict: beta, correlation.
    Falls back to beta=1.0, correlation=0.0 on insufficient data.
    """
    ticker_prices = _extract_prices(ticker_snapshots)
    market_prices = _extract_prices(market_snapshots)

    min_len = min(len(ticker_prices), len(market_prices))
    if min_len < MINIMUM_DAYS:
        return {"beta": 1.0, "correlation": 0.0}

    t_ret = np.diff(np.array(ticker_prices[-min_len:], dtype=float))
    m_ret = np.diff(np.array(market_prices[-min_len:], dtype=float))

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
    if not snapshots:
        return []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        return [entry["price"] for entry in latest.price_history]
    return [s.price for s in sorted(snapshots, key=lambda s: s.ts)]


def compute_beta(
    ticker_snapshots: list[MarketSnapshot],
    market_snapshots: list[MarketSnapshot],
) -> dict:
    """
    Compute proper beta (cov(ticker, market) / var(market)) and Pearson correlation.
    Requires ≥5 overlapping price points. Falls back to beta=1.0, correlation=0.0.
    """
    ticker_prices = _extract_prices(ticker_snapshots)
    market_prices = _extract_prices(market_snapshots)

    min_len = min(len(ticker_prices), len(market_prices))
    if min_len < MINIMUM_DAYS:
        return {"beta": 1.0, "correlation": 0.0}

    t_ret = np.diff(np.array(ticker_prices[-min_len:], dtype=float))
    m_ret = np.diff(np.array(market_prices[-min_len:], dtype=float))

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
