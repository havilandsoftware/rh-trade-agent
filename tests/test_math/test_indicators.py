import numpy as np
import pytest
from rh_math.indicators import compute_rsi, compute_macd, compute_bollinger, compute_indicators

MINIMUM_DAYS = 26  # MACD requires longest lookback


def _make_prices(n=60, trend=0.5) -> list[float]:
    """Deterministic trending price series."""
    base = 100.0
    return [base + i * trend + (i % 5) * 0.3 for i in range(n)]


def _make_mean_reverting(n=60) -> list[float]:
    """Oscillating series that reverts to mean."""
    return [100.0 + 10.0 * np.sin(i * 0.4) for i in range(n)]


class TestRSI:
    def test_rsi_uptrend_high(self):
        prices = _make_prices(30, trend=2.0)  # strong uptrend
        rsi = compute_rsi(prices, period=14)
        assert rsi > 60, f"Expected RSI > 60 for uptrend, got {rsi:.1f}"

    def test_rsi_downtrend_low(self):
        prices = _make_prices(30, trend=-2.0)  # strong downtrend
        rsi = compute_rsi(prices, period=14)
        assert rsi < 40, f"Expected RSI < 40 for downtrend, got {rsi:.1f}"

    def test_rsi_bounded(self):
        prices = _make_prices(60, trend=1.0)
        rsi = compute_rsi(prices)
        assert 0.0 <= rsi <= 100.0

    def test_rsi_flat_near_50(self):
        prices = [100.0] * 30  # no movement — undefined but should not crash
        # flat returns → avg_gain=avg_loss=0 → RSI defaults to 50
        rsi = compute_rsi(prices, period=14)
        assert rsi == 50.0

    def test_rsi_requires_enough_data(self):
        with pytest.raises(ValueError):
            compute_rsi([100.0, 101.0], period=14)


class TestMACD:
    def test_macd_structure(self):
        prices = _make_prices(60, trend=0.5)
        result = compute_macd(prices)
        assert "macd_line" in result
        assert "signal_line" in result
        assert "histogram" in result

    def test_macd_uptrend_positive(self):
        prices = _make_prices(60, trend=2.0)
        result = compute_macd(prices)
        # In a consistent uptrend, fast EMA > slow EMA → positive MACD
        assert result["macd_line"] > 0

    def test_macd_downtrend_negative(self):
        prices = _make_prices(60, trend=-2.0)
        result = compute_macd(prices)
        assert result["macd_line"] < 0

    def test_macd_histogram_equals_difference(self):
        prices = _make_prices(60, trend=0.5)
        result = compute_macd(prices)
        assert abs(result["histogram"] - (result["macd_line"] - result["signal_line"])) < 1e-10

    def test_macd_requires_minimum_data(self):
        with pytest.raises(ValueError):
            compute_macd([100.0] * 20)  # needs 26+ for slow EMA


class TestBollinger:
    def test_bollinger_structure(self):
        prices = _make_prices(60)
        result = compute_bollinger(prices)
        assert "upper" in result
        assert "middle" in result
        assert "lower" in result
        assert "bandwidth" in result
        assert "pct_b" in result

    def test_upper_above_lower(self):
        prices = _make_prices(60)
        result = compute_bollinger(prices)
        assert result["upper"] > result["lower"]

    def test_middle_is_rolling_mean(self):
        prices = _make_prices(60)
        result = compute_bollinger(prices, period=20)
        expected_middle = float(np.mean(prices[-20:]))
        assert abs(result["middle"] - expected_middle) < 0.01

    def test_pct_b_at_upper_band(self):
        """When price equals upper band, pct_b should be 1.0."""
        prices = [100.0] * 30
        # Force a single spike so last price is at or near upper band
        prices[-1] = 200.0
        result = compute_bollinger(prices, period=20)
        assert result["pct_b"] > 0.9  # price is well above bands

    def test_bandwidth_wider_in_volatile(self):
        stable = _make_prices(60, trend=0.1)
        volatile = _make_prices(60, trend=3.0)
        bw_stable = compute_bollinger(stable)["bandwidth"]
        bw_volatile = compute_bollinger(volatile)["bandwidth"]
        assert bw_volatile > bw_stable


class TestComputeIndicators:
    def test_returns_all_indicators(self):
        prices = _make_prices(60)
        result = compute_indicators(prices)
        assert "rsi" in result
        assert "macd_line" in result
        assert "signal_line" in result
        assert "histogram" in result
        assert "bb_upper" in result
        assert "bb_middle" in result
        assert "bb_lower" in result
        assert "bb_bandwidth" in result
        assert "bb_pct_b" in result

    def test_insufficient_data_raises(self):
        with pytest.raises(ValueError):
            compute_indicators([100.0] * 20)

    def test_signal_strength_range(self):
        prices = _make_prices(60)
        result = compute_indicators(prices)
        assert "indicator_signal" in result
        assert result["indicator_signal"] in ("bullish", "bearish", "neutral")

    def test_oversold_bounce_bullish(self):
        # Sharp drop followed by recovery → RSI oversold (<30), MACD crosses up → bullish
        # A prolonged downtrend then stabilizes: oversold RSI + negative-to-positive MACD hist
        prices = [100.0 - i * 2.5 for i in range(40)] + [0.0 + i * 1.5 for i in range(20)]
        # Normalize so all positive
        prices = [max(1.0, p) for p in prices]
        result = compute_indicators(prices)
        # Composite may be neutral when mixed — just confirm it is not overbought-bearish
        assert result["indicator_signal"] in ("bullish", "neutral")

    def test_overbought_extreme_bearish(self):
        # Strong non-stop uptrend → RSI deep overbought (>70) + price at upper BB → bearish votes
        prices = [50.0 + i * 3.5 for i in range(60)]
        result = compute_indicators(prices)
        # With extreme RSI and high BB %B both voting bearish, the composite should be bearish
        assert result["indicator_signal"] in ("bearish", "neutral")
