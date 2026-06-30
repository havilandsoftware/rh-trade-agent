import numpy as np
from .models import MarketSnapshot
from .utils import get_prices, safe_returns

MINIMUM_TICKERS = 3
MINIMUM_DAYS = 20


def compute_linear_algebra(ticker: str, all_snapshots: dict[str, list[MarketSnapshot]]) -> dict:
    """
    Portfolio-level signals using PCA and covariance analysis.
    Requires ≥3 active tickers and ≥20 days of price history each.
    Returns eigenvector_score (exposure to dominant market factor) and
    concentration_score (mean absolute correlation with other tickers).
    """
    if len(all_snapshots) < MINIMUM_TICKERS:
        raise ValueError(f"compute_linear_algebra requires ≥{MINIMUM_TICKERS} tickers, got {len(all_snapshots)}")

    returns_matrix = _build_returns_matrix(all_snapshots)

    if returns_matrix.shape[0] < MINIMUM_TICKERS:
        raise ValueError("Insufficient valid price series after filtering")

    n_days = returns_matrix.shape[1] if returns_matrix.ndim == 2 else 0
    if n_days < MINIMUM_DAYS - 1:
        raise ValueError(f"compute_linear_algebra requires ≥{MINIMUM_DAYS} days of price history")

    cov_matrix = np.cov(returns_matrix)
    eigenvalues, eigenvectors = np.linalg.eigh(cov_matrix)
    # eigh returns ascending — dominant factor is last column
    dominant_eigenvector = eigenvectors[:, -1]

    tickers = list(all_snapshots.keys())
    ticker_idx = tickers.index(ticker) if ticker in tickers else 0

    raw_loading = abs(float(dominant_eigenvector[ticker_idx]))
    max_loading = float(np.max(np.abs(dominant_eigenvector)))
    eigenvector_score = raw_loading / max_loading if max_loading > 0 else 0.0

    ticker_returns = returns_matrix[ticker_idx]
    correlations = []
    for i, t in enumerate(tickers):
        if t == ticker:
            continue
        other_returns = returns_matrix[i]
        if np.std(ticker_returns) > 0 and np.std(other_returns) > 0:
            corr = float(np.corrcoef(ticker_returns, other_returns)[0, 1])
            if not np.isnan(corr):
                correlations.append(abs(corr))

    concentration_score = float(np.mean(correlations)) if correlations else 0.0
    total_variance = float(np.sum(np.abs(eigenvalues)))

    return {
        "eigenvector_score": round(eigenvector_score, 4),
        "concentration_score": round(concentration_score, 4),
        "dominant_factor_variance_pct": round(float(eigenvalues[-1] / total_variance) if total_variance > 0 else 0.0, 4),
    }


def _build_returns_matrix(all_snapshots: dict[str, list[MarketSnapshot]]) -> np.ndarray:
    all_returns = []
    for snapshots in all_snapshots.values():
        prices = get_prices(snapshots)
        if len(prices) < 2:
            continue
        prices_arr = np.array(prices, dtype=float)
        if np.any(prices_arr <= 0):
            continue  # skip tickers with zero or negative prices
        returns = safe_returns(prices)
        all_returns.append(returns)

    if not all_returns:
        return np.empty((0, 0))

    min_len = min(len(r) for r in all_returns)
    return np.array([r[-min_len:] for r in all_returns])
