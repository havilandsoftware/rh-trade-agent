"""
Inference model: learns from historical strategy signals → next-day returns.

Sits alongside the 4 math strategies as a 5th signal source. It does NOT replace
them — it learns patterns in how their combined signals predict outcomes, providing
faster and potentially more accurate signals after training on backtest data.

Architecture: GradientBoostingClassifier (3-class: UP / DOWN / NEUTRAL)
  - Features: all strategy signals (z_score, sharpe, momentum, RSI, eig, etc.)
  - Label: next-day return direction (UP if >0.3%, DOWN if <-0.3%, else NEUTRAL)
  - Train: from rht_backtest_trades + rht_historical_data in any completed run
  - Inference: <1ms per ticker vs ~50ms for full strategy sweep

The model adds a StrategyVerdict(strategy="ml_inference") to the MultiStrategyBundle
if a trained model file is available at models/signal_model.joblib. When no model
exists, evaluate() behaves exactly as before (graceful degradation).

Training workflow:
  uv run python -m rh_math.inference --train --run-id <backtest_run_id>
  uv run python -m rh_math.inference --train  # uses most recent completed run

Evaluation:
  uv run python -m rh_math.inference --eval --run-id <run_id>
"""
from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np

MODEL_PATH = Path("models/signal_model.joblib")
META_PATH = Path("models/signal_model_meta.json")

# Return direction thresholds (%) — below/above these = DOWN/UP, else NEUTRAL
DOWN_THRESH = -0.003   # -0.3%
UP_THRESH = 0.003      # +0.3%

# Feature column names — must match what _extract_features produces
FEATURE_NAMES = [
    # Math strategy signals
    "z_score",
    "sharpe",
    "beta",
    "momentum",
    "acceleration",
    "volume_roc",
    "inflection",
    "rsi",
    "macd_histogram",
    "bb_pct_b",
    "eigenvector_score",
    "concentration_score",
    # Bundle aggregates
    "buy_count",
    "sell_count",
    "avg_buy_conviction",
    "avg_sell_conviction",
    "watchlist_score",
    # Sentiment
    "sentiment_score",
    # Macro regime
    "vix",
    "yield_curve",
    "yield_10y",
    "usd_index",
    # Technical context
    "price_vs_20d_avg",    # how far price is from its 20-day mean
    "volume_vs_20d_avg",   # volume surge indicator
    "hold_days_log",       # log(1 + hold_days) — captures LT vs ST position age
]

LABEL_MAP = {0: "DOWN", 1: "NEUTRAL", 2: "UP"}
LABEL_TO_ACTION = {"UP": "BUY", "DOWN": "SELL", "NEUTRAL": "HOLD"}


# ------------------------------------------------------------------ #
# Feature extraction
# ------------------------------------------------------------------ #

def extract_features_from_bundle(bundle, snapshot=None) -> np.ndarray | None:
    """
    Extract a flat feature vector from a MultiStrategyBundle + optional MarketSnapshot.
    Returns None if essential signals are missing (insufficient data).
    snapshot: the latest MarketSnapshot for the ticker (provides macro/sentiment).
    """
    sigs: dict = {}
    for v in bundle.verdicts:
        sigs.update({f"{v.strategy}__{k}": val for k, val in v.signals.items()})

    def _get(key: str, default: float = 0.0) -> float:
        if key in sigs:
            return float(sigs[key])
        for k, v_val in sigs.items():
            if k.endswith(f"__{key}"):
                return float(v_val) if v_val is not None else default
        return default

    # Macro from snapshot
    macro = {}
    sentiment_score = 0.5
    price_vs_20d = 0.0
    volume_vs_20d = 0.0
    if snapshot is not None:
        sent = snapshot.sentiment or {}
        sentiment_score = float(sent.get("reddit_score", 0.5))
        m = snapshot.macro or {}
        if isinstance(m, str):
            import json
            try:
                m = json.loads(m)
            except Exception:
                m = {}
        macro = m
        # Price relative to 20-day rolling mean
        history = snapshot.price_history or []
        if len(history) >= 20:
            recent_prices = [float(h["price"]) for h in history[-20:]]
            avg20 = sum(recent_prices) / len(recent_prices)
            if avg20 > 0:
                price_vs_20d = (snapshot.price - avg20) / avg20
            recent_vols = [float(h.get("volume", 0)) for h in history[-20:]]
            avg_vol20 = sum(recent_vols) / len(recent_vols)
            if avg_vol20 > 0:
                volume_vs_20d = (float(snapshot.volume) - avg_vol20) / avg_vol20

    try:
        features = [
            _get("z_score"),
            _get("sharpe"),
            _get("beta", 1.0),
            _get("momentum"),
            _get("acceleration"),
            _get("volume_roc"),
            float(_get("inflection_detected")),
            _get("rsi", 50.0),
            _get("macd_histogram"),
            _get("bb_pct_b", 0.5),
            _get("eigenvector_score"),
            _get("concentration_score"),
            float(bundle.buy_count),
            float(bundle.sell_count),
            float(bundle.avg_buy_conviction),
            float(bundle.avg_sell_conviction),
            float(bundle.watchlist_score),
            # New features
            sentiment_score,
            float(macro.get("vix") or 20.0),
            float(macro.get("yield_curve") or 0.0),
            float(macro.get("yield_10y") or 4.0),
            float(macro.get("usd_index") or 100.0),
            price_vs_20d,
            volume_vs_20d,
            0.0,  # hold_days_log — not available at inference time without position context
        ]
        arr = np.array(features, dtype=float)
        if np.any(np.isnan(arr)):
            arr = np.nan_to_num(arr, nan=0.0)
        return arr.reshape(1, -1)
    except Exception:
        return None


# ------------------------------------------------------------------ #
# Inference (used at runtime by strategies.evaluate)
# ------------------------------------------------------------------ #

_cached_model = None
_cached_mtime: float | None = None


def load_model():
    """Load (and cache) the trained model. Returns None if not available."""
    global _cached_model, _cached_mtime
    if not MODEL_PATH.exists():
        return None
    mtime = MODEL_PATH.stat().st_mtime
    if _cached_model is None or mtime != _cached_mtime:
        import joblib
        _cached_model = joblib.load(MODEL_PATH)
        _cached_mtime = mtime
    return _cached_model


def predict(bundle, snapshot=None) -> dict | None:
    """
    Run inference on a MultiStrategyBundle. Returns a signal dict or None.
    Dict: {action, conviction, label, probabilities}
    """
    model = load_model()
    if model is None:
        return None

    X = extract_features_from_bundle(bundle, snapshot=snapshot)
    if X is None:
        return None

    try:
        proba = model.predict_proba(X)[0]  # shape (3,) for DOWN/NEUTRAL/UP
        label_idx = int(np.argmax(proba))
        label = LABEL_MAP[label_idx]
        action = LABEL_TO_ACTION[label]
        conviction = float(np.max(proba))  # confidence = max class probability

        return {
            "action": action,
            "conviction": round(conviction, 4),
            "label": label,
            "prob_down": round(float(proba[0]), 4),
            "prob_neutral": round(float(proba[1]), 4),
            "prob_up": round(float(proba[2]), 4),
        }
    except Exception:
        return None


# ------------------------------------------------------------------ #
# Training (offline, run after seeding backtest data)
# ------------------------------------------------------------------ #

def _build_ohlcv_cache(client, tickers: list[str], start: str, end: str) -> dict:
    """Bulk-load OHLCV + macro + sentiment for fast per-row lookups during training."""
    cache: dict[str, dict[str, dict]] = {}
    page = 1000
    for ticker in tickers:
        rows, offset = [], 0
        while True:
            r = (client.table("rht_historical_data")
                 .select("date,close,volume,macro")
                 .eq("ticker", ticker).gte("date", start).lte("date", end)
                 .order("date").limit(page).offset(offset).execute())
            batch = r.data or []
            rows.extend(batch)
            if len(batch) < page:
                break
            offset += page
        cache[ticker] = {row["date"]: row for row in rows}

    # Sentiment
    sent_cache: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        rows, offset = [], 0
        while True:
            r = (client.table("rht_sentiment_cache")
                 .select("date,score").eq("ticker", ticker)
                 .gte("date", start).lte("date", end)
                 .limit(page).offset(offset).execute())
            batch = r.data or []
            rows.extend(batch)
            if len(batch) < page:
                break
            offset += page
        sent_cache[ticker] = {row["date"]: float(row["score"]) for row in rows}

    return {"ohlcv": cache, "sentiment": sent_cache}


def build_training_data(client, run_ids: list[str] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """
    Build (X, y) from one or more completed backtest runs.
    Uses all runs if run_ids is None (trains on full accumulated history).
    X: 26-feature vector (strategy signals + macro + sentiment + technical context)
    y: label (0=DOWN, 1=NEUTRAL, 2=UP) based on next-day return
    """
    import json

    if run_ids is None:
        result = (client.table("rht_backtest_runs")
                  .select("id,tickers,start_date,end_date")
                  .eq("status", "complete")
                  .order("completed_at", desc=True)
                  .limit(50).execute())
        run_ids = [r["id"] for r in (result.data or [])]
        if not run_ids:
            raise ValueError("No completed backtest runs found.")

    # Fetch trades across all runs
    all_trades = []
    tickers_set = set()
    date_range = [None, None]
    for rid in run_ids:
        r = (client.table("rht_backtest_trades")
             .select("ticker,date,price,signal_scores,hold_days")
             .eq("run_id", rid).eq("status", "approved")
             .order("date").execute())
        trades = r.data or []
        all_trades.extend(trades)
        for t in trades:
            tickers_set.add(t["ticker"])
            d = t["date"]
            if date_range[0] is None or d < date_range[0]:
                date_range[0] = d
            if date_range[1] is None or d > date_range[1]:
                date_range[1] = d

    if not all_trades:
        raise ValueError(f"No approved trades found for run_ids={run_ids}")

    print(f"  Building cache for {len(tickers_set)} tickers, {date_range[0]} → {date_range[1]}")
    data_cache = _build_ohlcv_cache(client, list(tickers_set), date_range[0] or "", date_range[1] or "")
    ohlcv = data_cache["ohlcv"]
    sentiment = data_cache["sentiment"]

    X_rows, y_rows = [], []

    for trade in all_trades:
        sigs = trade.get("signal_scores") or {}
        if not sigs:
            continue

        ticker = trade["ticker"]
        trade_date = trade["date"]

        # Next-day price — look in cache
        ticker_cache = ohlcv.get(ticker, {})
        sorted_dates = sorted(ticker_cache.keys())
        future_dates = [d for d in sorted_dates if d > trade_date]
        if not future_dates:
            continue
        next_row = ticker_cache[future_dates[0]]
        current_price = float(trade.get("price") or 0)
        next_price = float(next_row.get("close") or 0)
        if current_price <= 0 or next_price <= 0:
            continue

        # Macro from current date row
        cur_row = ticker_cache.get(trade_date, {})
        macro = cur_row.get("macro") or {}
        if isinstance(macro, str):
            try:
                macro = json.loads(macro)
            except Exception:
                macro = {}

        # Sentiment
        sent_score = sentiment.get(ticker, {}).get(trade_date, 0.5)

        # Price relative to 20-day rolling mean (use sorted cache)
        prior_dates = [d for d in sorted_dates if d <= trade_date][-20:]
        prior_prices = [float(ticker_cache[d]["close"]) for d in prior_dates if ticker_cache[d].get("close")]
        price_vs_20d = 0.0
        volume_vs_20d = 0.0
        if len(prior_prices) >= 5:
            avg20 = sum(prior_prices) / len(prior_prices)
            if avg20 > 0:
                price_vs_20d = (current_price - avg20) / avg20
            prior_vols = [float(ticker_cache[d].get("volume") or 0) for d in prior_dates]
            avg_vol20 = sum(prior_vols) / len(prior_vols) if prior_vols else 0
            cur_vol = float(cur_row.get("volume") or 0)
            if avg_vol20 > 0:
                volume_vs_20d = (cur_vol - avg_vol20) / avg_vol20

        hold_days = float(trade.get("hold_days") or 0)

        try:
            features = [
                float(sigs.get("z_score", 0.0) or 0.0),
                float(sigs.get("sharpe", 0.0) or 0.0),
                float(sigs.get("beta", 1.0) or 1.0),
                float(sigs.get("momentum", 0.0) or 0.0),
                float(sigs.get("acceleration", 0.0) or 0.0),
                float(sigs.get("volume_roc", 0.0) or 0.0),
                float(bool(sigs.get("inflection_detected", False))),
                float(sigs.get("rsi", 50.0) or 50.0),
                float(sigs.get("macd_histogram", 0.0) or 0.0),
                float(sigs.get("bb_pct_b", 0.5) or 0.5),
                float(sigs.get("eigenvector_score", 0.0) or 0.0),
                float(sigs.get("concentration_score", 0.0) or 0.0),
                float(sigs.get("buy_count", 0) or 0),
                float(sigs.get("sell_count", 0) or 0),
                float(sigs.get("avg_buy_conviction", 0.0) or 0.0),
                float(sigs.get("avg_sell_conviction", 0.0) or 0.0),
                float(sigs.get("watchlist_score", 0.5) or 0.5),
                # Enriched features
                sent_score,
                float(macro.get("vix") or 20.0),
                float(macro.get("yield_curve") or 0.0),
                float(macro.get("yield_10y") or 4.0),
                float(macro.get("usd_index") or 100.0),
                price_vs_20d,
                volume_vs_20d,
                float(np.log1p(hold_days)),
            ]
        except (TypeError, ValueError):
            continue

        arr = np.array(features, dtype=float)
        if np.any(np.isnan(arr)):
            arr = np.nan_to_num(arr, nan=0.0)

        ret = (next_price - current_price) / current_price
        label = 0 if ret < DOWN_THRESH else (2 if ret > UP_THRESH else 1)
        X_rows.append(arr)
        y_rows.append(label)

    if not X_rows:
        raise ValueError("No valid training samples could be built.")

    return np.array(X_rows), np.array(y_rows)


def train(client, run_id: str | None = None) -> dict:
    """
    Train the inference model from ALL completed backtest runs (or a specific one).
    Uses HistGradientBoosting with early stopping — faster and handles larger datasets.
    """
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.model_selection import cross_val_score
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import Pipeline
    import json
    import joblib

    run_ids = [run_id] if run_id else None
    if not run_id:
        result = (client.table("rht_backtest_runs")
                  .select("id,name,completed_at").eq("status", "complete")
                  .order("completed_at", desc=True).limit(50).execute())
        run_ids = [r["id"] for r in (result.data or [])]
        run_name = f"all {len(run_ids)} runs"
        print(f"Training on {len(run_ids)} completed runs")
    else:
        run_name = run_id
        run_ids = [run_id]
        print(f"Training on run {run_id}")

    X, y = build_training_data(client, run_ids)
    n = len(X)
    print(f"  {n} training samples, {X.shape[1]} features")

    if n < 30:
        raise ValueError(f"Too few samples ({n}). Need 30+.")

    unique, counts = np.unique(y, return_counts=True)
    class_dist = {LABEL_MAP[int(u)]: int(c) for u, c in zip(unique, counts)}
    print(f"  Class distribution: {class_dist}")

    # HistGradientBoosting handles mixed feature scales natively (no scaler needed)
    # and is 10-100x faster than GradientBoostingClassifier on large datasets
    model = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", HistGradientBoostingClassifier(
            max_iter=300,
            max_depth=5,
            learning_rate=0.05,
            min_samples_leaf=20,
            l2_regularization=0.1,
            early_stopping=True,
            validation_fraction=0.1,
            n_iter_no_change=15,
            random_state=42,
        )),
    ])

    cv_folds = min(5, max(2, n // 50))
    cv_scores = cross_val_score(model, X, y, cv=cv_folds, scoring="accuracy")
    cv_accuracy = float(np.mean(cv_scores))
    print(f"  CV accuracy: {cv_accuracy:.3f} (±{float(np.std(cv_scores)):.3f})")

    model.fit(X, y)

    MODEL_PATH.parent.mkdir(exist_ok=True)
    joblib.dump(model, MODEL_PATH)

    meta = {
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "run_ids": run_ids,
        "run_name": run_name,
        "n_samples": n,
        "n_features": int(X.shape[1]),
        "cv_accuracy": round(cv_accuracy, 4),
        "class_distribution": class_dist,
        "feature_names": FEATURE_NAMES,
        "model": "HistGradientBoostingClassifier",
        "thresholds": {"up": UP_THRESH, "down": DOWN_THRESH},
    }
    import json as _json
    META_PATH.write_text(_json.dumps(meta, indent=2))
    print(f"  Model saved to {MODEL_PATH}")
    return meta


def get_model_meta() -> dict | None:
    """Return metadata from the most recent training run, or None."""
    if not META_PATH.exists():
        return None
    import json
    return json.loads(META_PATH.read_text())


# ------------------------------------------------------------------ #
# CLI
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    import argparse
    from dotenv import load_dotenv
    from supabase import create_client

    load_dotenv()
    parser = argparse.ArgumentParser(description="Train or evaluate the inference model")
    parser.add_argument("--train", action="store_true", help="Train model from backtest data")
    parser.add_argument("--eval", action="store_true", help="Show model metadata and class report")
    parser.add_argument("--run-id", help="Specific backtest run_id to train from")
    args = parser.parse_args()

    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    if args.train:
        meta = train(client, run_id=args.run_id)
        print("\nTraining complete:")
        for k, v in meta.items():
            if k != "feature_names":
                print(f"  {k}: {v}")

    elif args.eval:
        meta = get_model_meta()
        if meta is None:
            print("No trained model found. Run --train first.")
        else:
            print("Model metadata:")
            for k, v in meta.items():
                if k != "feature_names":
                    print(f"  {k}: {v}")
            model = load_model()
            if model is not None:
                print(f"\nModel loaded OK from {MODEL_PATH}")
    else:
        parser.print_help()
