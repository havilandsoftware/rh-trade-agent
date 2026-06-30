import numpy as np
from .models import MarketSnapshot, SignalBundle
from .statistics import compute_statistics, compute_beta, MINIMUM_DAYS as STATS_MIN
from .calculus import compute_calculus, MINIMUM_DAYS as CALC_MIN
from .linear_algebra import compute_linear_algebra, MINIMUM_TICKERS, MINIMUM_DAYS as LA_MIN
from .indicators import compute_indicators, MINIMUM_DAYS as IND_MIN


def compute(
    ticker: str,
    snapshots: list[MarketSnapshot],
    all_snapshots: dict[str, list[MarketSnapshot]] | None = None,
) -> SignalBundle:
    """
    Decides which math modules to apply based on available data depth,
    then returns a normalized SignalBundle. Never raises — degrades gracefully.
    """
    prices = _get_prices(snapshots)
    n_days = len(prices)
    applied = []

    if n_days < STATS_MIN:
        return SignalBundle(
            ticker=ticker,
            momentum_score=0.5,
            volatility_score=0.5,
            sentiment_score=_sentiment_score(snapshots),
            market_correlation=0.0,
            z_score=0.0,
            beta=0.0,
            dominant_signal="neutral",
            explanation=f"Insufficient data ({n_days} days). Need {STATS_MIN}+ for signals.",
            data_quality="insufficient",
            applied_modules=[],
        )

    stats = compute_statistics(snapshots)
    applied.append("statistics")

    # Override beta/correlation with proper SPY-relative computation when available
    market_tickers = ("SPY", "QQQ", "IWM")
    for mkt in market_tickers:
        if all_snapshots and mkt in all_snapshots and ticker != mkt:
            beta_data = compute_beta(snapshots, all_snapshots[mkt])
            stats["beta"] = beta_data["beta"]
            stats["correlation"] = beta_data["correlation"]
            break

    calc = None
    if n_days >= CALC_MIN:
        calc = compute_calculus(snapshots)
        applied.append("calculus")

    la = None
    if (
        all_snapshots is not None
        and len(all_snapshots) >= MINIMUM_TICKERS
        and n_days >= LA_MIN
    ):
        try:
            la = compute_linear_algebra(ticker, all_snapshots)
            applied.append("linear_algebra")
        except ValueError:
            pass

    ind = None
    if n_days >= IND_MIN:
        try:
            ind = compute_indicators(prices)
            applied.append("indicators")
        except Exception:
            pass

    data_quality = "full" if "linear_algebra" in applied else ("partial" if "calculus" in applied else "partial")

    base_momentum = _normalize_momentum(calc["momentum"] if calc else 0.0, stats["rolling_std"])
    # Blend indicator signal into momentum score when available (25% weight)
    momentum_score = _blend_indicator_momentum(base_momentum, ind)
    volatility_score = _normalize_volatility(stats["rolling_std"], stats["rolling_mean"])
    sentiment_score = _sentiment_score(snapshots)
    dominant_signal = _dominant_signal(stats["z_score"], calc, ind)

    return SignalBundle(
        ticker=ticker,
        momentum_score=momentum_score,
        volatility_score=volatility_score,
        sentiment_score=sentiment_score,
        market_correlation=stats["correlation"],
        z_score=stats["z_score"],
        beta=stats["beta"],
        dominant_signal=dominant_signal,
        explanation=_explain(dominant_signal, stats, calc, ind),
        data_quality=data_quality,
        applied_modules=applied,
    )


def _get_prices(snapshots: list[MarketSnapshot]) -> list[float]:
    if not snapshots:
        return []
    latest = max(snapshots, key=lambda s: s.ts)
    if latest.price_history:
        return [e["price"] for e in latest.price_history]
    return [s.price for s in sorted(snapshots, key=lambda s: s.ts)]


def _normalize_momentum(momentum: float, rolling_std: float) -> float:
    if rolling_std == 0:
        return 0.5
    normalized = momentum / rolling_std  # in units of std
    return float(np.clip((normalized + 3) / 6, 0.0, 1.0))  # map [-3,3] -> [0,1]


def _normalize_volatility(rolling_std: float, rolling_mean: float) -> float:
    if rolling_mean == 0:
        return 0.0
    cv = rolling_std / rolling_mean  # coefficient of variation
    return float(np.clip(cv * 10, 0.0, 1.0))  # 10% CV = 1.0


def _sentiment_score(snapshots: list[MarketSnapshot]) -> float:
    for s in reversed(sorted(snapshots, key=lambda s: s.ts)):
        if s.sentiment:
            r = s.sentiment.get("reddit_score", 0.5)
            x = s.sentiment.get("x_score", 0.5)
            return float(np.clip((r + x) / 2, 0.0, 1.0))
    return 0.5  # neutral when no sentiment data


def _blend_indicator_momentum(base_momentum: float, ind: dict | None) -> float:
    """
    Blend the base momentum score with the indicator signal (25% weight).
    indicator_signal: bullish → nudge toward 1.0, bearish → nudge toward 0.0.
    """
    if not ind:
        return base_momentum
    ind_signal = ind.get("indicator_signal", "neutral")
    if ind_signal == "bullish":
        ind_score = 0.75
    elif ind_signal == "bearish":
        ind_score = 0.25
    else:
        ind_score = 0.5
    return float(np.clip(0.75 * base_momentum + 0.25 * ind_score, 0.0, 1.0))


def _dominant_signal(z_score: float, calc: dict | None, ind: dict | None = None) -> str:
    # Strong price extremes take top priority
    if z_score > 2.0:
        return "overbought"
    if z_score < -2.0:
        return "oversold"
    # When indicators agree on a reversal via RSI extremes, trust them
    if ind and calc and calc["inflection_detected"]:
        rsi = ind.get("rsi", 50)
        if rsi > 70 or rsi < 30:
            return "reversal"
    # Clear directional momentum beats reversal when momentum magnitude is
    # meaningful. Only label reversal when inflection present AND momentum weak.
    if calc:
        momentum_magnitude = abs(calc["momentum"])
        if calc["inflection_detected"] and momentum_magnitude < 0.5:
            return "reversal"
        return "momentum_up" if calc["momentum"] > 0 else "momentum_down"
    return "neutral"


def _explain(dominant_signal: str, stats: dict, calc: dict | None, ind: dict | None = None) -> str:
    z = stats["z_score"]
    momentum_str = f"momentum {calc['momentum']:+.3f}" if calc else ""
    ind_note = ""
    if ind:
        ind_note = f" RSI={ind['rsi']:.0f}, MACD hist={ind['histogram']:+.3f}."
    if dominant_signal == "reversal":
        return f"Momentum inflection detected — possible trend reversal. Z-score: {z:.2f}.{ind_note}"
    if dominant_signal == "overbought":
        return f"Price is {z:.1f} std devs above rolling mean — overbought territory.{ind_note}"
    if dominant_signal == "oversold":
        return f"Price is {abs(z):.1f} std devs below rolling mean — oversold territory.{ind_note}"
    if dominant_signal == "momentum_up":
        return f"Positive momentum ({momentum_str}), z-score {z:.2f}.{ind_note}"
    if dominant_signal == "momentum_down":
        return f"Negative momentum ({momentum_str}), z-score {z:.2f}.{ind_note}"
    return f"No dominant signal. Z-score {z:.2f}, rolling std {stats['rolling_std']:.3f}.{ind_note}"
