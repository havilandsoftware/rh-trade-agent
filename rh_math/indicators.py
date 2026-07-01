import numpy as np

MINIMUM_DAYS = 26  # MACD slow period — longest lookback required


def compute_rsi(prices: list[float], period: int = 14) -> float:
    """
    Relative Strength Index (Wilder's smoothed method).
    Returns RSI in [0, 100]. Returns 50.0 if no price movement.
    Raises ValueError if len(prices) < period + 1.
    """
    if len(prices) < period + 1:
        raise ValueError(f"RSI requires at least {period + 1} prices, got {len(prices)}")

    arr = np.array(prices, dtype=float)
    deltas = np.diff(arr)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    # Seed with simple average over first period
    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))

    # Wilder's smoothing for remaining bars
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 50.0 if avg_gain == 0 else 100.0

    rs = avg_gain / avg_loss
    return float(100.0 - 100.0 / (1.0 + rs))


def compute_macd(
    prices: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> dict:
    """
    MACD = EMA(fast) - EMA(slow); signal line = EMA(macd, signal period).
    Returns dict: macd_line, signal_line, histogram.
    Raises ValueError if insufficient data.
    """
    if len(prices) < slow:
        raise ValueError(f"MACD requires at least {slow} prices, got {len(prices)}")

    arr = np.array(prices, dtype=float)
    ema_fast = _ema(arr, fast)
    ema_slow = _ema(arr, slow)

    # MACD series starts where both EMAs are valid (from slow period onward)
    macd_series = ema_fast[slow - 1:] - ema_slow[slow - 1:]
    signal_series = _ema(macd_series, signal)

    # Use final values
    macd_val = float(macd_series[-1])
    signal_val = float(signal_series[-1])

    return {
        "macd_line": macd_val,
        "signal_line": signal_val,
        "histogram": macd_val - signal_val,
    }


def compute_bollinger(prices: list[float], period: int = 20, num_std: float = 2.0) -> dict:
    """
    Bollinger Bands: middle = SMA(period), upper/lower = middle ± num_std × std.
    Returns dict: upper, middle, lower, bandwidth, pct_b (0=lower band, 1=upper band).
    """
    if len(prices) < period:
        raise ValueError(f"Bollinger requires at least {period} prices, got {len(prices)}")

    arr = np.array(prices[-period:], dtype=float)
    middle = float(np.mean(arr))
    std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
    upper = middle + num_std * std
    lower = middle - num_std * std
    bandwidth = (upper - lower) / middle if middle != 0 else 0.0

    last_price = float(prices[-1])
    band_range = upper - lower
    pct_b = (last_price - lower) / band_range if band_range > 0 else 0.5

    return {
        "upper": upper,
        "middle": middle,
        "lower": lower,
        "bandwidth": bandwidth,
        "pct_b": pct_b,
    }


def compute_indicators(prices: list[float]) -> dict:
    """
    Run RSI, MACD, and Bollinger Bands on the price series.
    Also synthesizes a composite indicator_signal: 'bullish', 'bearish', or 'neutral'.
    Raises ValueError if len(prices) < MINIMUM_DAYS.
    """
    if len(prices) < MINIMUM_DAYS:
        raise ValueError(f"compute_indicators requires {MINIMUM_DAYS}+ prices, got {len(prices)}")

    rsi = compute_rsi(prices)
    macd = compute_macd(prices)
    bb = compute_bollinger(prices)

    indicator_signal = _composite_signal(rsi, macd["histogram"], bb["pct_b"])

    return {
        "rsi": rsi,
        "macd_line": macd["macd_line"],
        "signal_line": macd["signal_line"],
        "histogram": macd["histogram"],
        "bb_upper": bb["upper"],
        "bb_middle": bb["middle"],
        "bb_lower": bb["lower"],
        "bb_bandwidth": bb["bandwidth"],
        "bb_pct_b": bb["pct_b"],
        "indicator_signal": indicator_signal,
    }


def _ema(arr: np.ndarray, period: int) -> np.ndarray:
    """Exponential moving average with standard multiplier 2/(period+1)."""
    k = 2.0 / (period + 1)
    ema = np.empty(len(arr))
    ema[0] = arr[0]
    for i in range(1, len(arr)):
        ema[i] = arr[i] * k + ema[i - 1] * (1 - k)
    return ema


def _composite_signal(rsi: float, macd_histogram: float, pct_b: float) -> str:
    """
    Weighted vote across three indicators:
      RSI: <30 oversold/bullish, >70 overbought/bearish
      MACD histogram: >0 bullish, <0 bearish
      BB pct_b: <0.2 near lower band/bullish, >0.8 near upper band/bearish
    2+ bullish votes → bullish; 2+ bearish → bearish; else neutral.
    """
    bullish_votes = 0
    bearish_votes = 0

    # RSI: <30 oversold → bullish bounce likely; >70 overbought → bearish reversal likely
    if rsi < 30:
        bullish_votes += 1
    elif rsi > 70:
        bearish_votes += 1

    # MACD histogram: positive = bullish momentum; negative = bearish
    if macd_histogram > 0:
        bullish_votes += 1
    elif macd_histogram < 0:
        bearish_votes += 1

    # Bollinger %B: <0.2 near lower band → oversold/bullish; >0.8 near upper band → overbought/bearish
    if pct_b < 0.2:
        bullish_votes += 1
    elif pct_b > 0.8:
        bearish_votes += 1

    if bullish_votes >= 2:
        return "bullish"
    if bearish_votes >= 2:
        return "bearish"
    return "neutral"
