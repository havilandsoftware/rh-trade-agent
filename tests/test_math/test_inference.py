"""
Tests for the ML inference model: feature extraction, training, and prediction.
"""
import pytest
import numpy as np
from unittest.mock import MagicMock, patch
from pathlib import Path


def _make_bundle(buy_count=2, sell_count=0, hold_count=1):
    """Build a minimal MultiStrategyBundle-like object for testing."""
    from rh_math.strategies import MultiStrategyBundle, StrategyVerdict
    return MultiStrategyBundle(
        ticker="AAPL",
        verdicts=[
            StrategyVerdict(
                strategy="statistics",
                action="BUY",
                conviction=0.7,
                rationale="oversold",
                signals={"z_score": -2.1, "sharpe": 0.8, "beta": 1.1},
            ),
            StrategyVerdict(
                strategy="calculus",
                action="BUY",
                conviction=0.6,
                rationale="positive momentum",
                signals={"momentum": 0.4, "acceleration": 0.1, "inflection_detected": False, "volume_roc": 0.05},
            ),
            StrategyVerdict(
                strategy="indicators",
                action="BUY",
                conviction=0.5,
                rationale="bullish",
                signals={"rsi": 28.0, "macd_histogram": 0.3, "bb_pct_b": 0.15},
            ),
        ],
        buy_count=buy_count,
        sell_count=sell_count,
        hold_count=hold_count,
        avg_buy_conviction=0.6,
        avg_sell_conviction=0.0,
        dominant_action="BUY",
        dominant_strategy="statistics",
        watchlist_score=0.75,
    )


class TestFeatureExtraction:
    def test_extracts_correct_number_of_features(self):
        from rh_math.inference import extract_features_from_bundle, FEATURE_NAMES
        bundle = _make_bundle()
        X = extract_features_from_bundle(bundle)
        assert X is not None
        assert X.shape == (1, len(FEATURE_NAMES))

    def test_z_score_extracted(self):
        from rh_math.inference import extract_features_from_bundle, FEATURE_NAMES
        bundle = _make_bundle()
        X = extract_features_from_bundle(bundle)
        z_idx = FEATURE_NAMES.index("z_score")
        assert abs(X[0, z_idx] - (-2.1)) < 0.001

    def test_rsi_extracted(self):
        from rh_math.inference import extract_features_from_bundle, FEATURE_NAMES
        bundle = _make_bundle()
        X = extract_features_from_bundle(bundle)
        rsi_idx = FEATURE_NAMES.index("rsi")
        assert abs(X[0, rsi_idx] - 28.0) < 0.001

    def test_buy_count_extracted(self):
        from rh_math.inference import extract_features_from_bundle, FEATURE_NAMES
        bundle = _make_bundle(buy_count=3, sell_count=1)
        X = extract_features_from_bundle(bundle)
        bc_idx = FEATURE_NAMES.index("buy_count")
        sc_idx = FEATURE_NAMES.index("sell_count")
        assert X[0, bc_idx] == 3.0
        assert X[0, sc_idx] == 1.0

    def test_no_nan_in_output(self):
        from rh_math.inference import extract_features_from_bundle
        bundle = _make_bundle()
        X = extract_features_from_bundle(bundle)
        assert not np.any(np.isnan(X))

    def test_empty_bundle_returns_array(self):
        from rh_math.inference import extract_features_from_bundle
        from rh_math.strategies import MultiStrategyBundle
        bundle = MultiStrategyBundle(
            ticker="AAPL", verdicts=[],
            buy_count=0, sell_count=0, hold_count=0,
            avg_buy_conviction=0.0, avg_sell_conviction=0.0,
            dominant_action="HOLD", dominant_strategy="none",
            watchlist_score=0.5,
        )
        X = extract_features_from_bundle(bundle)
        assert X is not None
        assert not np.any(np.isnan(X))


class TestModelLoadAndPredict:
    def test_predict_returns_none_when_no_model(self, tmp_path, monkeypatch):
        """Without a trained model file, predict() returns None gracefully."""
        import rh_math.inference as inf_mod
        monkeypatch.setattr(inf_mod, "MODEL_PATH", tmp_path / "nonexistent.joblib")
        monkeypatch.setattr(inf_mod, "_cached_model", None)
        monkeypatch.setattr(inf_mod, "_cached_mtime", None)
        bundle = _make_bundle()
        result = inf_mod.predict(bundle)
        assert result is None

    def test_predict_with_trained_model(self, tmp_path, monkeypatch):
        """With a trained model, predict returns a valid signal dict."""
        from sklearn.ensemble import GradientBoostingClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.pipeline import Pipeline
        import joblib
        import rh_math.inference as inf_mod

        # Train a tiny model on synthetic data
        X = np.random.rand(60, len(inf_mod.FEATURE_NAMES))
        y = np.random.choice([0, 1, 2], size=60)
        model = Pipeline([("sc", StandardScaler()), ("clf", GradientBoostingClassifier(n_estimators=5, random_state=0))])
        model.fit(X, y)

        model_path = tmp_path / "signal_model.joblib"
        joblib.dump(model, model_path)

        monkeypatch.setattr(inf_mod, "MODEL_PATH", model_path)
        monkeypatch.setattr(inf_mod, "_cached_model", None)
        monkeypatch.setattr(inf_mod, "_cached_mtime", None)

        bundle = _make_bundle()
        result = inf_mod.predict(bundle)

        assert result is not None
        assert result["action"] in ("BUY", "SELL", "HOLD")
        assert 0.0 <= result["conviction"] <= 1.0
        assert abs(result["prob_up"] + result["prob_down"] + result["prob_neutral"] - 1.0) < 0.01


class TestStrategyIntegration:
    def test_ml_verdict_absent_when_no_model(self, monkeypatch):
        """evaluate() returns only math-strategy verdicts when no model is trained."""
        from rh_math import inference as inf_mod
        monkeypatch.setattr(inf_mod, "MODEL_PATH", Path("/tmp/nonexistent_model_xyz.joblib"))
        monkeypatch.setattr(inf_mod, "_cached_model", None)
        monkeypatch.setattr(inf_mod, "_cached_mtime", None)

        from rh_math.strategies import evaluate
        from rh_math.models import MarketSnapshot
        from datetime import datetime, timezone

        prices = [100.0 + i * 0.5 for i in range(30)]
        snaps = [MarketSnapshot(
            ticker="AAPL",
            ts=datetime.now(timezone.utc),
            price=prices[-1],
            volume=1_000_000,
            price_history=[{"price": p, "volume": 1000} for p in prices],
        )]
        bundle = evaluate("AAPL", snaps)
        strategy_names = {v.strategy for v in bundle.verdicts}
        assert "ml_inference" not in strategy_names

    def test_ml_verdict_present_when_model_loaded(self, tmp_path, monkeypatch):
        """evaluate() includes ml_inference verdict when model file exists."""
        from sklearn.ensemble import GradientBoostingClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.pipeline import Pipeline
        import joblib
        import rh_math.inference as inf_mod

        X = np.random.rand(60, len(inf_mod.FEATURE_NAMES))
        y = np.random.choice([0, 1, 2], size=60)
        model = Pipeline([("sc", StandardScaler()), ("clf", GradientBoostingClassifier(n_estimators=5, random_state=0))])
        model.fit(X, y)

        model_path = tmp_path / "signal_model.joblib"
        joblib.dump(model, model_path)

        monkeypatch.setattr(inf_mod, "MODEL_PATH", model_path)
        monkeypatch.setattr(inf_mod, "_cached_model", None)
        monkeypatch.setattr(inf_mod, "_cached_mtime", None)

        from rh_math.strategies import evaluate
        from rh_math.models import MarketSnapshot
        from datetime import datetime, timezone

        prices = [100.0 + i * 0.5 for i in range(30)]
        snaps = [MarketSnapshot(
            ticker="AAPL",
            ts=datetime.now(timezone.utc),
            price=prices[-1],
            volume=1_000_000,
            price_history=[{"price": p, "volume": 1000} for p in prices],
        )]
        bundle = evaluate("AAPL", snaps)
        strategy_names = {v.strategy for v in bundle.verdicts}
        assert "ml_inference" in strategy_names


class TestIndicatorRSILogic:
    """Regression tests for the RSI/BB composite signal direction fix."""

    def test_rsi_oversold_is_bullish(self):
        """RSI < 30 should contribute to bullish votes, not bearish."""
        from rh_math.indicators import _composite_signal
        # RSI=20 (oversold) + MACD positive + BB neutral
        signal = _composite_signal(rsi=20.0, macd_histogram=0.1, pct_b=0.5)
        assert signal == "bullish"

    def test_rsi_overbought_is_bearish(self):
        """RSI > 70 should contribute to bearish votes, not bullish."""
        from rh_math.indicators import _composite_signal
        # RSI=80 (overbought) + MACD negative + BB neutral
        signal = _composite_signal(rsi=80.0, macd_histogram=-0.1, pct_b=0.5)
        assert signal == "bearish"

    def test_bb_lower_band_is_bullish(self):
        """BB pct_b < 0.2 (near lower band) should be bullish."""
        from rh_math.indicators import _composite_signal
        signal = _composite_signal(rsi=45.0, macd_histogram=0.2, pct_b=0.1)
        assert signal == "bullish"

    def test_bb_upper_band_is_bearish(self):
        """BB pct_b > 0.8 (near upper band) should be bearish."""
        from rh_math.indicators import _composite_signal
        signal = _composite_signal(rsi=55.0, macd_histogram=-0.2, pct_b=0.9)
        assert signal == "bearish"
