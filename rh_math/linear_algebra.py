import numpy as np
from .models import MarketSnapshot

MINIMUM_TICKERS = 3
MINIMUM_DAYS = 20


def compute_linear_algebra(ticker: str, all_snapshots: dict[str, list[MarketSnapshot]]) -> dict:
    """
    Portfolio-level signals using PCA and covariance analysis.
    Requires >=3 active tickers and >=20 days of price history each.
    Returns eigenvector_score (exposure to dominant market factor) and
    concentration_score (how correlated this ticker is with the portfolio).
    """
    if len(all_snapshots) < MINIMUM_TICKERS:
        raise ValueError(f"compute_linear_algebra requires minimum {MINIMUM_TICKERS} tickers, got {len(all_snapshots)}")

    returns_matrix = _build_returns_matrix(all_snapshots)

    n_days = returns_matrix.shape[1] if returns_matrix.ndim == 2 else 0
    if n_days < MINIMUM_DAYS - 1:  # returns = prices - 1
        raise ValueError(f"compute_linear_algebra requires minimum {MINIMUM_DAYS} days of price history")

    # Covariance matrix across tickers
    cov_matrix = np.cov(returns_matrix)

    # PCA: first eigenvector = dominant market factor
    eigenvalues, eigenvectors = np.linalg.eigh(cov_matrix)
    # eigh returns sorted ascending — dominant factor is last
    dominant_eigenvector = eigenvectors[:, -1]

    tickers = list(all_snapshots.keys())
    ticker_idx = tickers.index(ticker) if ticker in tickers else 0

    # Eigenvector score: this ticker's loading on the dominant factor, normalized to [0,1]
    raw_loading = abs(float(dominant_eigenvector[ticker_idx]))
    max_loading = float(np.max(np.abs(dominant_eigenvector)))
    eigenvector_score = raw_loading / max_loading if max_loading > 0 else 0.0

    # Concentration score: mean absolute correlation of this ticker with all others
    ticker_returns = returns_matrix[ticker_idx]
    correlations = []
    for i, t in enumerate(tickers):
        if t != ticker:
            other_returns = returns_matrix[i]
            if np.std(ticker_returns) > 0 and np.std(other_returns) > 0:
                corr = float(np.corrcoef(ticker_returns, other_returns)[0, 1])
                correlations.append(abs(corr))
    concentration_score = float(np.mean(correlations)) if correlations else 0.0

    return {
        "eigenvector_score": round(eigenvector_score, 4),
        "concentration_score": round(concentration_score, 4),
        "dominant_factor_variance_pct": round(float(eigenvalues[-1] / np.sum(eigenvalues)), 4),
    }


def _build_returns_matrix(all_snapshots: dict[str, list[MarketSnapshot]]) -> np.ndarray:
    all_returns = []
    for snapshots in all_snapshots.values():
        latest = max(snapshots, key=lambda s: s.ts)
        if latest.price_history:
            prices = np.array([e["price"] for e in latest.price_history], dtype=float)
        else:
            prices = np.array([s.price for s in sorted(snapshots, key=lambda s: s.ts)], dtype=float)
        returns = np.diff(prices) / prices[:-1]
        all_returns.append(returns)

    # Align to shortest series
    min_len = min(len(r) for r in all_returns)
    return np.array([r[-min_len:] for r in all_returns])
