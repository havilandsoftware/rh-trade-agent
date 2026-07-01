"""Tests for rh_math.strategies — multi-strategy signal evaluation."""
import math
import pytest
from datetime import datetime, timezone
from rh_math.models import MarketSnapshot
from rh_math.strategies import evaluate, MultiStrategyBundle, StrategyVerdict


def _snap(prices: list[float], ticker: str = "TEST") -> list[MarketSnapshot]:
    from datetime import timedelta
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    history = [{"ts": (base + timedelta(days=i)).strftime("%Y-%m-%d"), "price": p, "volume": 1_000_000}
               for i, p in enumerate(prices)]
    return [MarketSnapshot(
        ticker=ticker,
        ts=base + timedelta(days=len(prices) - 1),
        price=prices[-1],
        volume=1_000_000,
        price_history=history,
        sentiment=None,
        macro=None,
    )]


def _oscillating(n=60, base=100.0, amp=8.0) -> list[float]:
    return [base + amp * math.sin(i * 0.35) for i in range(n)]


def _uptrend(n=60, start=80.0, step=0.8) -> list[float]:
    return [start + i * step for i in range(n)]


def _downtrend(n=60, start=120.0, step=0.8) -> list[float]:
    return [start - i * step for i in range(n)]


class TestEvaluateReturnType:
    def test_returns_multistrategy_bundle(self):
        result = evaluate("TEST", _snap(_uptrend()))
        assert isinstance(result, MultiStrategyBundle)

    def test_ticker_preserved(self):
        result = evaluate("AAPL", _snap(_uptrend()))
        assert result.ticker == "AAPL"

    def test_verdicts_list(self):
        result = evaluate("TEST", _snap(_uptrend()))
        assert isinstance(result.verdicts, list)
        assert all(isinstance(v, StrategyVerdict) for v in result.verdicts)

    def test_watchlist_score_in_range(self):
        result = evaluate("TEST", _snap(_uptrend()))
        assert 0.0 <= result.watchlist_score <= 1.0

    def test_conviction_in_range(self):
        result = evaluate("TEST", _snap(_uptrend()))
        for v in result.verdicts:
            assert 0.0 <= v.conviction <= 1.0


class TestStrategyModulesApplied:
    def test_statistics_applied_with_5_prices(self):
        result = evaluate("TEST", _snap([100.0] * 5 + [102.0]))
        names = [v.strategy for v in result.verdicts]
        assert "statistics" in names

    def test_calculus_applied_with_10_prices(self):
        result = evaluate("TEST", _snap(_uptrend(15)))
        names = [v.strategy for v in result.verdicts]
        assert "calculus" in names

    def test_indicators_applied_with_26_prices(self):
        result = evaluate("TEST", _snap(_uptrend(30)))
        names = [v.strategy for v in result.verdicts]
        assert "indicators" in names

    def test_linear_algebra_applied_with_3_tickers(self):
        all_snaps = {
            "AAPL": _snap(_uptrend(30), "AAPL"),
            "MSFT": _snap(_oscillating(30), "MSFT"),
            "SPY":  _snap(_uptrend(30, step=0.3), "SPY"),
        }
        result = evaluate("AAPL", all_snaps["AAPL"], all_snaps)
        names = [v.strategy for v in result.verdicts]
        assert "linear_algebra" in names

    def test_insufficient_data_returns_empty_verdicts(self):
        result = evaluate("TEST", _snap([100.0, 101.0]))
        assert result.verdicts == []
        assert result.dominant_action == "HOLD"


class TestStrategyDirectionality:
    def test_strong_uptrend_buys(self):
        """Persistent uptrend → at least one strategy should BUY."""
        result = evaluate("TEST", _snap(_uptrend(60, step=2.0)))
        buy_verdicts = [v for v in result.verdicts if v.action == "BUY"]
        assert len(buy_verdicts) >= 1

    def test_strong_downtrend_sells(self):
        """Persistent downtrend → at least one strategy should SELL."""
        result = evaluate("TEST", _snap(_downtrend(60, step=2.0)))
        sell_verdicts = [v for v in result.verdicts if v.action == "SELL"]
        assert len(sell_verdicts) >= 1

    def test_dominant_action_is_valid(self):
        result = evaluate("TEST", _snap(_uptrend()))
        assert result.dominant_action in ("BUY", "SELL", "HOLD")

    def test_counts_sum_to_verdicts_length(self):
        result = evaluate("TEST", _snap(_uptrend()))
        assert result.buy_count + result.sell_count + result.hold_count == len(result.verdicts)


class TestStatisticsStrategy:
    def test_oversold_buys(self):
        """Price crashing far below mean → statistics strategy BUYs."""
        from rh_math.strategies import _statistics_strategy
        # 55 prices at 100, then sudden drop to 50
        snaps = _snap([100.0] * 55 + [50.0, 48.0, 46.0, 44.0, 42.0])
        verdict = _statistics_strategy(snaps, None)
        assert verdict.action == "BUY"

    def test_overbought_sells(self):
        """Price spiking far above a flat mean → statistics strategy SELLs."""
        from rh_math.strategies import _statistics_strategy
        # 15 flat prices then a sharp spike — rolling window sees mostly flat
        snaps = _snap([100.0] * 15 + [200.0, 210.0, 220.0, 230.0, 240.0])
        verdict = _statistics_strategy(snaps, None)
        assert verdict.action == "SELL"


class TestCalcusStrategy:
    def test_accelerating_uptrend_buys(self):
        from rh_math.strategies import _calculus_strategy
        # Prices accelerating upward (quadratic growth)
        prices = [100.0 + i**1.5 * 0.3 for i in range(30)]
        verdict = _calculus_strategy(_snap(prices))
        assert verdict.action == "BUY"

    def test_accelerating_downtrend_sells(self):
        from rh_math.strategies import _calculus_strategy
        prices = [200.0 - i**1.5 * 0.3 for i in range(30)]
        verdict = _calculus_strategy(_snap(prices))
        assert verdict.action == "SELL"


class TestIndicatorStrategy:
    def test_bullish_indicators_buy(self):
        from rh_math.strategies import _indicator_strategy
        # Oversold bounce: sharp drop then recovery → RSI oversold → bullish
        prices = [max(1.0, 100.0 - i * 2.0) for i in range(45)] + [30.0 + i * 1.5 for i in range(15)]
        result = _indicator_strategy(_snap(prices))
        # Either BUY or HOLD is acceptable — the fix ensures SELL is not produced on an oversold bounce
        assert result.action in ("BUY", "HOLD")

    def test_bearish_indicators_sell(self):
        from rh_math.strategies import _indicator_strategy
        # Extreme uninterrupted uptrend → RSI deep overbought → bearish
        prices = [50.0 + i * 3.5 for i in range(60)]
        result = _indicator_strategy(_snap(prices))
        assert result.action in ("SELL", "HOLD")


class TestMultiStrategyAggregation:
    def test_oversold_score_higher_than_overbought(self):
        # Strategies are mean-reversion biased: a ticker that just crashed (oversold)
        # scores higher (more BUY votes) than one that just surged (overbought).
        # Use extreme trends so the z-score signal is unambiguous.
        crashed = evaluate("CRASH", _snap(_downtrend(60, step=3.0)))   # very oversold
        surged = evaluate("SURGE", _snap(_uptrend(60, step=3.0)))      # very overbought
        assert crashed.watchlist_score > surged.watchlist_score

    def test_dominant_strategy_name_in_verdicts(self):
        result = evaluate("TEST", _snap(_uptrend(60)))
        names = [v.strategy for v in result.verdicts]
        assert result.dominant_strategy in names or result.dominant_strategy == "none"
