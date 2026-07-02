"""
Multi-strategy signal synthesis.

Each math module produces an independent StrategyVerdict with its own action and
conviction score.  The Watchlist agent uses agreement count and watchlist_score for
add/remove decisions.  The Monitor agent uses the highest-conviction verdict to
determine action type and size — different strategies fire on different market regimes.

Strategies:
  statistics     — mean-reversion / z-score (requires ≥5 prices)
  calculus       — momentum and acceleration, first/second derivative (requires ≥10)
  indicators     — RSI, MACD, Bollinger Bands consensus (requires ≥26)
  linear_algebra — portfolio factor exposure via PCA (requires ≥3 tickers, ≥20 prices each)

Each strategy accepts an optional StrategyConfig so thresholds are independently tunable
without touching logic.  Strategies run concurrently via ThreadPoolExecutor.

Adding a new strategy:
  1. Write a function with signature:
       def _my_strategy(snapshots, cfg=DEFAULT_CONFIG) -> StrategyVerdict
  2. Register it in _STRATEGY_SPECS below with its minimum price requirement.
  3. Done — evaluate() picks it up automatically.
"""
from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass
from typing import Callable, Literal

import numpy as np

from .config import StrategyConfig, DEFAULT_CONFIG
from .models import MarketSnapshot
from .utils import get_prices
from .statistics import compute_statistics, compute_beta
from .calculus import compute_calculus
from .indicators import compute_indicators
from .linear_algebra import compute_linear_algebra, MINIMUM_TICKERS

Action = Literal["BUY", "SELL", "HOLD"]


@dataclass
class StrategyVerdict:
    """Output of a single strategy module."""
    strategy: str       # module name
    action: Action      # BUY | SELL | HOLD
    conviction: float   # 0.0 (weak) → 1.0 (strong)
    rationale: str      # one-line human-readable explanation
    signals: dict       # raw module outputs for diagnostics / dashboard


@dataclass
class MultiStrategyBundle:
    """Aggregated output across all active strategies for one ticker."""
    ticker: str
    verdicts: list[StrategyVerdict]
    buy_count: int
    sell_count: int
    hold_count: int
    avg_buy_conviction: float    # mean conviction of BUY votes
    avg_sell_conviction: float   # mean conviction of SELL votes
    dominant_action: Action      # action with highest total conviction weight
    dominant_strategy: str       # strategy driving the dominant action
    watchlist_score: float       # 0–1 (buy_conviction / total_conviction)


# ------------------------------------------------------------------ #
# Public entry point
# ------------------------------------------------------------------ #

def evaluate(
    ticker: str,
    snapshots: list[MarketSnapshot],
    all_snapshots: dict[str, list[MarketSnapshot]] | None = None,
    market_snapshots: list[MarketSnapshot] | None = None,
    config: StrategyConfig = DEFAULT_CONFIG,
) -> MultiStrategyBundle:
    """
    Run all applicable strategy modules concurrently and return a MultiStrategyBundle.
    Strategies that lack sufficient data are skipped gracefully.

    Args:
        ticker:          Target ticker symbol.
        snapshots:       Price snapshots for the target ticker.
        all_snapshots:   All ticker snapshots (enables linear_algebra strategy).
        market_snapshots: SPY snapshots for beta computation (optional).
        config:          Per-strategy threshold overrides (defaults to DEFAULT_CONFIG).
    """
    prices = get_prices(snapshots)
    n = len(prices)

    # Collect which strategies are eligible based on data availability
    tasks: list[tuple[str, Callable]] = []

    if n >= 5:
        tasks.append(("statistics", lambda: _statistics_strategy(snapshots, market_snapshots, config)))
    if n >= 10:
        tasks.append(("calculus", lambda: _calculus_strategy(snapshots, config)))
    if n >= 26:
        tasks.append(("indicators", lambda: _indicator_strategy(snapshots, config)))
    if all_snapshots and len(all_snapshots) >= MINIMUM_TICKERS and n >= 20:
        tasks.append(("linear_algebra", lambda: _linear_algebra_strategy(ticker, all_snapshots, config)))

    if not tasks:
        return _empty_bundle(ticker)

    # Run strategies concurrently — they are CPU-bound numpy ops with no shared state
    verdicts: list[StrategyVerdict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {pool.submit(fn): name for name, fn in tasks}
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                verdicts.append(future.result())
            except Exception as exc:
                # Individual strategy failure must not crash the whole evaluation
                verdicts.append(StrategyVerdict(
                    strategy=name,
                    action="HOLD",
                    conviction=0.1,
                    rationale=f"Strategy error: {exc}",
                    signals={"error": str(exc)},
                ))

    # Sentiment strategy uses snapshot.sentiment — runs without price-history minimum
    latest_snapshot = snapshots[-1] if snapshots else None
    sentiment_verdict = _sentiment_strategy(latest_snapshot, config)
    if sentiment_verdict is not None:
        verdicts.append(sentiment_verdict)

    # Build a partial bundle from math strategies, then augment with ML inference
    partial = _aggregate(ticker, verdicts)
    ml_verdict = _ml_inference_strategy(partial, latest_snapshot)
    if ml_verdict is not None:
        verdicts.append(ml_verdict)
        return _aggregate(ticker, verdicts)

    return partial


# ------------------------------------------------------------------ #
# Individual strategy modules
# ------------------------------------------------------------------ #

def _statistics_strategy(
    snapshots: list[MarketSnapshot],
    market_snapshots: list[MarketSnapshot] | None,
    config: StrategyConfig = DEFAULT_CONFIG,
) -> StrategyVerdict:
    """
    Mean-reversion via z-score and Sharpe.
    Oversold (z < oversold_z): BUY.  Overbought (z > overbought_z): SELL.
    Positive Sharpe with mild z: mild BUY bias.
    Conviction scales with distance from threshold.
    Negative beta (inverse correlation with market) dampens conviction.
    """
    cfg = config.statistics
    stats = compute_statistics(snapshots)
    z = stats["z_score"]
    sharpe = stats["sharpe"]

    if market_snapshots:
        beta_data = compute_beta(snapshots, market_snapshots)
        beta = beta_data["beta"]
    else:
        # No market data — assume market-neutral (beta=1) rather than using variance proxy
        beta = 1.0

    # Negative beta means inverse correlation — dampen conviction
    beta_factor = max(0.3, min(1.5, abs(beta))) if beta >= 0 else 0.5

    if z < cfg.oversold_z:
        action: Action = "BUY"
        raw = (abs(z) - abs(cfg.oversold_z)) / 2.5
        conviction = float(np.clip(raw * beta_factor, 0.1, 1.0))
        rationale = f"Oversold: z={z:.2f} ({abs(z):.1f}σ below mean). Sharpe={sharpe:.2f}, beta={beta:.2f}."
    elif z > cfg.overbought_z:
        action = "SELL"
        raw = (z - cfg.overbought_z) / 2.5
        conviction = float(np.clip(raw, 0.1, 1.0))
        rationale = f"Overbought: z={z:.2f} ({z:.1f}σ above mean). Beta={beta:.2f}."
    elif sharpe > cfg.sharpe_buy_threshold and z > -0.5:
        action = "BUY"
        conviction = float(np.clip(sharpe / cfg.sharpe_conviction_scale, 0.1, 0.5))
        rationale = f"Positive risk-adjusted return: Sharpe={sharpe:.2f}, z={z:.2f}."
    else:
        action = "HOLD"
        conviction = 0.15
        rationale = f"No mean-reversion signal. z={z:.2f}, Sharpe={sharpe:.2f}."

    return StrategyVerdict(
        strategy="statistics",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"z_score": z, "sharpe": sharpe, "beta": beta},
    )


def _calculus_strategy(
    snapshots: list[MarketSnapshot],
    config: StrategyConfig = DEFAULT_CONFIG,
) -> StrategyVerdict:
    """
    Momentum/acceleration via first and second derivatives.
    Inflection detected: HOLD (direction change — wait for confirmation).
    Both momentum and acceleration positive: BUY; both negative: SELL.
    Only momentum (no acceleration confirmation): mild BUY/SELL.
    """
    cfg = config.calculus
    calc = compute_calculus(snapshots)
    mom = calc["momentum"]
    acc = calc["acceleration"]
    inflect = calc["inflection_detected"]

    prices = get_prices(snapshots)
    price_scale = abs(float(np.mean(prices[-5:]))) if len(prices) >= 5 else 1.0
    if price_scale == 0:
        price_scale = 1.0

    if inflect:
        return StrategyVerdict(
            strategy="calculus",
            action="HOLD",
            conviction=0.3,
            rationale="Inflection detected — momentum reversing direction. Waiting for confirmation.",
            signals={"momentum": mom, "acceleration": acc, "inflection_detected": True},
        )

    # Gate on minimum momentum magnitude — ignore noise below threshold
    if abs(mom) < cfg.momentum_min:
        return StrategyVerdict(
            strategy="calculus",
            action="HOLD",
            conviction=0.1,
            rationale=f"Momentum below minimum threshold ({abs(mom):.4f} < {cfg.momentum_min:.4f}).",
            signals={"momentum": mom, "acceleration": acc, "inflection_detected": False},
        )

    if mom > 0 and acc > 0:
        action: Action = "BUY"
        base_conv = mom / price_scale * cfg.momentum_conviction_scale
        acc_boost = abs(acc) / price_scale * cfg.acceleration_weight
        conviction = float(np.clip(base_conv + acc_boost, 0.2, 1.0))
        rationale = f"Positive momentum ({mom:+.3f}) accelerating ({acc:+.3f})."
    elif mom < 0 and acc < 0:
        action = "SELL"
        base_conv = abs(mom) / price_scale * cfg.momentum_conviction_scale
        acc_boost = abs(acc) / price_scale * cfg.acceleration_weight
        conviction = float(np.clip(base_conv + acc_boost, 0.2, 1.0))
        rationale = f"Negative momentum ({mom:+.3f}) accelerating downward ({acc:+.3f})."
    elif mom > 0:
        action = "BUY"
        conviction = float(np.clip(mom / price_scale * cfg.momentum_mild_scale, 0.1, 0.5))
        rationale = f"Positive momentum ({mom:+.3f}), acceleration neutral."
    elif mom < 0:
        action = "SELL"
        conviction = float(np.clip(abs(mom) / price_scale * cfg.momentum_mild_scale, 0.1, 0.5))
        rationale = f"Negative momentum ({mom:+.3f}), acceleration neutral."
    else:
        action = "HOLD"
        conviction = 0.1
        rationale = "Flat momentum."

    return StrategyVerdict(
        strategy="calculus",
        action=action,
        conviction=conviction,
        rationale=rationale,
        signals={"momentum": mom, "acceleration": acc, "inflection_detected": False},
    )


def _indicator_strategy(
    snapshots: list[MarketSnapshot],
    config: StrategyConfig = DEFAULT_CONFIG,
) -> StrategyVerdict:
    """
    RSI, MACD, and Bollinger Band consensus.
    Composite bullish/bearish vote from compute_indicators.
    RSI extremes boost conviction; MACD histogram magnitude scales it.
    """
    cfg = config.indicators
    prices = get_prices(snapshots)
    ind = compute_indicators(prices)

    rsi = ind["rsi"]
    hist = ind["histogram"]
    pct_b = ind["bb_pct_b"]
    ind_signal = ind["indicator_signal"]

    if ind_signal == "bullish":
        action: Action = "BUY"
        rsi_boost = max(0.0, (cfg.rsi_oversold - rsi) / cfg.rsi_oversold) if rsi < cfg.rsi_oversold else 0.0
        conviction = float(np.clip(cfg.base_conviction + rsi_boost + abs(hist) / 5, 0.3, 1.0))
        rationale = f"Bullish: RSI={rsi:.0f}, MACD hist={hist:+.3f}, BB%={pct_b:.2f}."
    elif ind_signal == "bearish":
        action = "SELL"
        rsi_boost = max(0.0, (rsi - cfg.rsi_overbought) / (100 - cfg.rsi_overbought)) if rsi > cfg.rsi_overbought else 0.0
        conviction = float(np.clip(cfg.base_conviction + rsi_boost + abs(hist) / 5, 0.3, 1.0))
        rationale = f"Bearish: RSI={rsi:.0f}, MACD hist={hist:+.3f}, BB%={pct_b:.2f}."
    else:
        action = "HOLD"
        conviction = 0.2
        rationale = f"Mixed/neutral: RSI={rsi:.0f}, MACD hist={hist:+.3f}."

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
    config: StrategyConfig = DEFAULT_CONFIG,
) -> StrategyVerdict:
    """
    PCA eigenvector factor exposure across the watchlist.
    High concentration (>conc_sell_threshold): SELL — too correlated, adds systemic risk.
    High eigenvector score + low concentration: BUY — well-aligned with market factor.
    Low eigenvector score: HOLD — ticker moves independently; need more evidence.
    """
    cfg = config.linear_algebra
    try:
        la = compute_linear_algebra(ticker, all_snapshots)
    except (ValueError, Exception) as exc:
        return StrategyVerdict(
            strategy="linear_algebra",
            action="HOLD",
            conviction=0.1,
            rationale=f"Portfolio analysis unavailable: {exc}",
            signals={},
        )

    eig = la["eigenvector_score"]
    conc = la["concentration_score"]
    var_pct = la["dominant_factor_variance_pct"]

    if conc > cfg.conc_sell_threshold:
        action: Action = "SELL"
        conviction = float(np.clip((conc - cfg.conc_sell_threshold) / (1 - cfg.conc_sell_threshold), 0.3, 1.0))
        rationale = f"High portfolio concentration ({conc:.2f}) — correlated risk, reduce exposure."
    elif eig > cfg.eig_buy_threshold and conc < cfg.conc_sell_threshold - 0.2:
        action = "BUY"
        conviction = float(np.clip((eig - cfg.eig_buy_threshold) / (1 - cfg.eig_buy_threshold), 0.2, 0.8))
        rationale = f"Strong factor alignment (eig={eig:.2f}) with manageable concentration ({conc:.2f})."
    elif eig < cfg.eig_hold_threshold:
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


def _sentiment_strategy(snapshot: "MarketSnapshot | None",
                         config: StrategyConfig = DEFAULT_CONFIG) -> "StrategyVerdict | None":
    """
    News sentiment signal via VADER scores stored in MarketSnapshot.sentiment.
    Score is 0.0–1.0 (0.5 = neutral).  Only fires if score deviates meaningfully.
    Thresholds are configurable via config.sentiment.
    """
    if snapshot is None:
        return None

    sent = snapshot.sentiment
    if not sent:
        return None

    scores = [v for v in [sent.get("reddit_score"), sent.get("x_score")] if v is not None]
    if not scores:
        return None

    score = sum(scores) / len(scores)
    cfg = config.sentiment
    buy_floor = cfg.buy_floor
    sell_ceil = cfg.sell_ceiling

    if score > buy_floor:
        conviction = float(np.clip((score - buy_floor) / (1.0 - buy_floor), 0.1, 0.6))
        return StrategyVerdict(
            strategy="sentiment",
            action="BUY",
            conviction=conviction,
            rationale=f"Positive news sentiment: score={score:.3f} (floor={buy_floor:.2f}).",
            signals={"sentiment_score": score},
        )
    elif score < sell_ceil:
        conviction = float(np.clip((sell_ceil - score) / sell_ceil, 0.1, 0.6))
        return StrategyVerdict(
            strategy="sentiment",
            action="SELL",
            conviction=conviction,
            rationale=f"Negative news sentiment: score={score:.3f} (ceiling={sell_ceil:.2f}).",
            signals={"sentiment_score": score},
        )
    return None


# ------------------------------------------------------------------ #
# Aggregation
# ------------------------------------------------------------------ #

def _aggregate(ticker: str, verdicts: list[StrategyVerdict]) -> MultiStrategyBundle:
    if not verdicts:
        return _empty_bundle(ticker)

    buy_conv = [v.conviction for v in verdicts if v.action == "BUY"]
    sell_conv = [v.conviction for v in verdicts if v.action == "SELL"]
    hold_count = sum(1 for v in verdicts if v.action == "HOLD")

    total_buy = sum(buy_conv)
    total_sell = sum(sell_conv)

    if total_buy >= total_sell:
        dominant_action: Action = "BUY" if total_buy > 0 else "HOLD"
        candidates = [v for v in verdicts if v.action == dominant_action]
        dominant = max(candidates, key=lambda v: v.conviction) if candidates else verdicts[0]
    else:
        dominant_action = "SELL"
        dominant = max((v for v in verdicts if v.action == "SELL"), key=lambda v: v.conviction)

    avg_buy = float(np.mean(buy_conv)) if buy_conv else 0.0
    avg_sell = float(np.mean(sell_conv)) if sell_conv else 0.0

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


def _ml_inference_strategy(partial_bundle: MultiStrategyBundle, snapshot: "MarketSnapshot | None" = None) -> StrategyVerdict | None:
    """
    Optional 5th strategy: runs the trained gradient boosting model on the
    partial bundle produced by the 4 math strategies. Returns None when no
    trained model exists (graceful degradation — behaviour identical to before).
    """
    try:
        from .inference import predict
        result = predict(partial_bundle, snapshot=snapshot)
        if result is None:
            return None
        action: Action = result["action"]
        conviction = result["conviction"]
        label = result["label"]
        return StrategyVerdict(
            strategy="ml_inference",
            action=action,
            conviction=float(np.clip(conviction, 0.1, 1.0)),
            rationale=(
                f"ML model: {label} (p_up={result['prob_up']:.2f}, "
                f"p_down={result['prob_down']:.2f}, p_neutral={result['prob_neutral']:.2f})"
            ),
            signals={
                "label": label,
                "prob_up": result["prob_up"],
                "prob_down": result["prob_down"],
                "prob_neutral": result["prob_neutral"],
            },
        )
    except Exception:
        return None


def _empty_bundle(ticker: str) -> MultiStrategyBundle:
    return MultiStrategyBundle(
        ticker=ticker,
        verdicts=[],
        buy_count=0, sell_count=0, hold_count=0,
        avg_buy_conviction=0.0, avg_sell_conviction=0.0,
        dominant_action="HOLD", dominant_strategy="none",
        watchlist_score=0.5,
    )
