"""
Multi-strategy signal synthesis.

Each math module produces an independent Strategy verdict with its own
action recommendation and conviction score. The watchlist and monitor
agents consume these verdicts to make decisions that reflect the full
diversity of analytical approaches rather than a single blended number.

Strategies:
  StatisticsStrategy  — mean-reversion / z-score based
  CalcusStrategy      — momentum and acceleration (first/second derivative)
  IndicatorStrategy   — RSI, MACD, Bollinger Bands consensus
  LinearAlgebraStrategy — portfolio-level factor exposure (PCA/eigenvector)

Each returns a StrategyVerdict dataclass. The Watchlist agent uses an
agreement threshold (how many strategies agree) for add/remove decisions.
The Monitor agent uses the highest-conviction strategy to determine action
type and size, giving different entry triggers on different market regimes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from .models import MarketSnapshot, SignalBundle
from .statistics import compute_statistics, compute_beta
from .calculus import compute_calculus
from .indicators import compute_indicators
from .linear_algebra import compute_linear_algebra, MINIMUM_TICKERS

Action = Literal["BUY", "SELL", "HOLD"]


@dataclass
class StrategyVerdict:
    """Output of a single strategy module."""
    strategy: str       # name of the strategy
    action: Action      # BUY | SELL | HOLD
    conviction: float   # 0.0 (weak) to 1.0 (strong)
    rationale: str      # one-line explanation
    signals: dict       # raw module outputs for diagnostics


@dataclass
class MultiStrategyBundle:
    """Aggregated output across all active strategies for one ticker."""
    ticker: str
    verdicts: list[StrategyVerdict]
    # Derived summary
    buy_count: int
    sell_count: int
    hold_count: int
    avg_buy_conviction: float   # mean conviction of BUY votes
    avg_sell_conviction: float  # mean conviction of SELL votes
    dominant_action: Action     # action with highest total conviction
    dominant_strategy: str      # which strategy drives the dominant action
    watchlist_score: float      # 0–1 score for add/keep on watchlist


# ------------------------------------------------------------------ #
# Public entry point
# ------------------------------------------------------------------ #

def evaluate(
    ticker: str,
    snapshots: list[MarketSnapshot],
    all_snapshots: dict[str, list[MarketSnapshot]] | None = None,
    market_snapshots: list[MarketSnapshot] | None = None,
) -> MultiStrategyBundle:
    """
    Run all applicable strategy modules and return a MultiStrategyBundle.
    Gracefully skips modules that lack sufficient data.
    """
    prices = _get_prices(snapshots)
    n = len(prices)
    verdicts: list[StrategyVerdict] = []

    if n >= 5:
        verdicts.append(_statistics_strategy(snapshots, market_snapshots))

    if n >= 10:
        verdicts.append(_calculus_strategy(snapshots))

    if n >= 26:
        verdicts.append(_indicator_strategy(snapshots))

    if all_snapshots and len(all_snapshots) >= MINIMUM_TICKERS and n >= 20:
        verdicts.append(_linear_algebra_strategy(ticker, all_snapshots))

    return _aggregate(ticker, verdicts)


# ------------------------------------------------------------------ #
# Individual strategies
# ------------------------------------------------------------------ #

def _statistics_strategy(
    snapshots: list[MarketSnapshot],
    market_snapshots: list[MarketSnapshot] | None,
) -> StrategyVerdict:
    """
    Mean-reversion strategy using z-score.
    - Oversold (z < -1.5): BUY — price likely to revert toward mean
    - Overbought (z > +2.0): SELL — price extended above mean
    - Positive Sharpe + mild z: mild BUY bias
    Conviction scales with |z_score| distance from threshold.
    """
    stats = compute_statistics(snapshots)
    z = stats["z_score"]
    sharpe = stats["sharpe"]

    if market_snapshots:
        beta_data = compute_beta(snapshots, market_snapshots)
        beta = beta_data["beta"]
    else:
        beta = stats["beta"]

    if z < -1.5:
        action: Action = "BUY"
        conviction = float(np.clip(abs(z + 1.5) / 2.0, 0.1, 1.0))
        rationale = f"Oversold: z={z:.2f}, price {abs(z):.1f}σ below mean. Sharpe={sharpe:.2f}."
    elif z > 2.0:
        action = "SELL"
        conviction = float(np.clip((z - 2.0) / 2.0, 0.1, 1.0))
        rationale = f"Overbought: z={z:.2f}, price {z:.1f}σ above mean."
    elif sharpe > 0.5 and z > -0.5:
        action = "BUY"
        conviction = float(np.clip(sharpe / 3.0, 0.1, 0.5))
        rationale = f"Positive risk-adjusted return: Sharpe={sharpe:.2f}, z={z:.2f}."
    else:
        action = "HOLD"
        conviction = 0.2
        rationale = f"No mean-reversion signal. z={z:.2f}, Sharpe={sharpe:.2f}."

    return StrategyVerdict(
        strategy="statistics",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"z_score": z, "sharpe": sharpe, "beta": beta},
    )


def _calculus_strategy(snapshots: list[MarketSnapshot]) -> StrategyVerdict:
    """
    Momentum and acceleration strategy using first/second derivatives.
    - Strong positive momentum + positive acceleration: BUY
    - Strong negative momentum + negative acceleration: SELL
    - Inflection detected: HOLD (regime change — wait for confirmation)
    - Positive momentum alone: mild BUY
    Conviction scales with momentum magnitude relative to price.
    """
    calc = compute_calculus(snapshots)
    mom = calc["momentum"]
    acc = calc["acceleration"]
    inflect = calc["inflection_detected"]

    prices = _get_prices(snapshots)
    price_scale = abs(np.mean(prices[-5:])) if prices else 1.0

    if inflect:
        action: Action = "HOLD"
        conviction = 0.3
        rationale = f"Inflection detected — momentum changing direction. Waiting for confirmation."
    elif mom > 0 and acc > 0:
        action = "BUY"
        conviction = float(np.clip(mom / price_scale * 10, 0.2, 1.0))
        rationale = f"Positive momentum (mom={mom:+.3f}) accelerating (acc={acc:+.3f})."
    elif mom < 0 and acc < 0:
        action = "SELL"
        conviction = float(np.clip(abs(mom) / price_scale * 10, 0.2, 1.0))
        rationale = f"Negative momentum (mom={mom:+.3f}) accelerating downward (acc={acc:+.3f})."
    elif mom > 0:
        action = "BUY"
        conviction = float(np.clip(mom / price_scale * 5, 0.1, 0.5))
        rationale = f"Positive momentum (mom={mom:+.3f}), acceleration neutral."
    elif mom < 0:
        action = "SELL"
        conviction = float(np.clip(abs(mom) / price_scale * 5, 0.1, 0.5))
        rationale = f"Negative momentum (mom={mom:+.3f}), acceleration neutral."
    else:
        action = "HOLD"
        conviction = 0.1
        rationale = "Flat momentum."

    return StrategyVerdict(
        strategy="calculus",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"momentum": mom, "acceleration": acc, "inflection_detected": inflect},
    )


def _indicator_strategy(snapshots: list[MarketSnapshot]) -> StrategyVerdict:
    """
    Technical indicator strategy using RSI, MACD, and Bollinger Bands.
    - RSI < 30 (oversold) + MACD positive crossover: strong BUY
    - RSI > 70 (overbought) + MACD negative: strong SELL
    - MACD histogram positive + price near lower BB: BUY
    - MACD histogram negative + price near upper BB: SELL
    Uses the 3-indicator vote from compute_indicators as primary signal,
    with RSI extremes boosting conviction.
    """
    prices = _get_prices(snapshots)
    ind = compute_indicators(prices)

    rsi = ind["rsi"]
    hist = ind["histogram"]
    pct_b = ind["bb_pct_b"]
    ind_signal = ind["indicator_signal"]

    if ind_signal == "bullish":
        action: Action = "BUY"
        rsi_boost = max(0, (30 - rsi) / 30) if rsi < 30 else 0
        conviction = float(np.clip(0.5 + rsi_boost + abs(hist) / 5, 0.3, 1.0))
        rationale = f"Indicators bullish: RSI={rsi:.0f}, MACD hist={hist:+.3f}, BB%={pct_b:.2f}."
    elif ind_signal == "bearish":
        action = "SELL"
        rsi_boost = max(0, (rsi - 70) / 30) if rsi > 70 else 0
        conviction = float(np.clip(0.5 + rsi_boost + abs(hist) / 5, 0.3, 1.0))
        rationale = f"Indicators bearish: RSI={rsi:.0f}, MACD hist={hist:+.3f}, BB%={pct_b:.2f}."
    else:
        action = "HOLD"
        conviction = 0.2
        rationale = f"Indicators mixed/neutral: RSI={rsi:.0f}, MACD hist={hist:+.3f}."

    return StrategyVerdict(
        strategy="indicators",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"rsi": rsi, "macd_histogram": hist, "bb_pct_b": pct_b, "indicator_signal": ind_signal},
    )


def _linear_algebra_strategy(
    ticker: str,
    all_snapshots: dict[str, list[MarketSnapshot]],
) -> StrategyVerdict:
    """
    Portfolio-factor strategy using PCA eigenvector decomposition.
    - High eigenvector_score (>0.7) + low concentration: BUY — ticker is
      well-aligned with dominant market factor, diversification benefit low.
    - High concentration_score (>0.8): SELL — too correlated with portfolio,
      adds risk without return differentiation.
    - Low eigenvector_score (<0.3): HOLD — ticker moves independently; need
      more evidence before committing.
    Conviction scales with distance from the thresholds.
    """
    try:
        la = compute_linear_algebra(ticker, all_snapshots)
    except ValueError:
        return StrategyVerdict(
            strategy="linear_algebra",
            action="HOLD",
            conviction=0.1,
            rationale="Insufficient tickers for portfolio analysis.",
            signals={},
        )

    eig = la["eigenvector_score"]
    conc = la["concentration_score"]
    var_pct = la["dominant_factor_variance_pct"]

    if conc > 0.8:
        action: Action = "SELL"
        conviction = float(np.clip((conc - 0.8) / 0.2, 0.3, 1.0))
        rationale = f"High portfolio concentration ({conc:.2f}) — correlated risk, reduce exposure."
    elif eig > 0.7 and conc < 0.6:
        action = "BUY"
        conviction = float(np.clip((eig - 0.7) / 0.3, 0.2, 0.8))
        rationale = f"Strong factor alignment (eigenvector={eig:.2f}) with low concentration ({conc:.2f})."
    elif eig < 0.3:
        action = "HOLD"
        conviction = 0.2
        rationale = f"Low factor exposure ({eig:.2f}) — ticker moves independently of market."
    else:
        action = "HOLD"
        conviction = 0.3
        rationale = f"Moderate factor exposure (eig={eig:.2f}, conc={conc:.2f})."

    return StrategyVerdict(
        strategy="linear_algebra",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"eigenvector_score": eig, "concentration_score": conc, "dominant_factor_variance_pct": var_pct},
    )


# ------------------------------------------------------------------ #
# Aggregation
# ------------------------------------------------------------------ #

def _aggregate(ticker: str, verdicts: list[StrategyVerdict]) -> MultiStrategyBundle:
    if not verdicts:
        return MultiStrategyBundle(
            ticker=ticker,
            verdicts=[],
            buy_count=0, sell_count=0, hold_count=0,
            avg_buy_conviction=0.0, avg_sell_conviction=0.0,
            dominant_action="HOLD", dominant_strategy="none",
            watchlist_score=0.5,
        )

    buy_conv = [v.conviction for v in verdicts if v.action == "BUY"]
    sell_conv = [v.conviction for v in verdicts if v.action == "SELL"]
    hold_count = sum(1 for v in verdicts if v.action == "HOLD")

    total_buy = sum(buy_conv)
    total_sell = sum(sell_conv)

    if total_buy >= total_sell:
        dominant_action: Action = "BUY" if total_buy > 0 else "HOLD"
        dominant = max((v for v in verdicts if v.action == dominant_action), key=lambda v: v.conviction, default=verdicts[0])
    else:
        dominant_action = "SELL"
        dominant = max((v for v in verdicts if v.action == "SELL"), key=lambda v: v.conviction)

    avg_buy = float(np.mean(buy_conv)) if buy_conv else 0.0
    avg_sell = float(np.mean(sell_conv)) if sell_conv else 0.0

    # Watchlist score: fraction of strategies that are BUY, weighted by conviction
    total_conviction = sum(v.conviction for v in verdicts) or 1.0
    watchlist_score = float(np.clip(total_buy / total_conviction, 0.0, 1.0))

    return MultiStrategyBundle(
        ticker=ticker,
        verdicts=verdicts,
        buy_count=len(buy_conv),
        sell_count=len(sell_conv),
        hold_count=hold_count,
        avg_buy_conviction=round(avg_buy, 4),
        avg_sell_conviction=round(avg_sell, 4),
        dominant_action=dominant_action,
        dominant_strategy=dominant.strategy,
        watchlist_score=round(watchlist_score, 4),
    )


# ------------------------------------------------------------------ #
# Helpers
# ------------------------------------------------------------------ #

def _get_prices(snapshots: list[MarketSnapshot]) -> list[float]:
    if not snapshots:
        return []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        return [e["price"] for e in latest.price_history]
    return [s.price for s in sorted(snapshots, key=lambda s: s.ts)]
