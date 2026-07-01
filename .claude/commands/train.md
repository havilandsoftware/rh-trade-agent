# /train — Train the ML inference model from backtest data

Trains a GradientBoostingClassifier on historical strategy signals → next-day returns
from a completed backtest run. Once trained, the model runs as a 5th strategy (ml_inference)
alongside the 4 math strategies, adding a fast learned signal to every evaluation.

The model is saved to `models/signal_model.joblib` and loaded automatically by
`strategies.evaluate()` on every subsequent call — no restart needed.

## Prerequisites

Must have at least one completed backtest run with ≥30 approved trades.
Run `/seed` and `/backtest` first if you haven't already.

## Usage

```bash
# Train from most recent completed backtest run
uv run python -m rh_math.inference --train

# Train from a specific run
uv run python -m rh_math.inference --train --run-id <uuid>

# Check model status and accuracy
uv run python -m rh_math.inference --eval
```

## What it learns

Features: z_score, Sharpe, beta, momentum, acceleration, RSI, MACD histogram,
BB %B, eigenvector score, concentration, buy/sell strategy counts, convictions

Label: next-day return direction — UP (>+0.3%), DOWN (<-0.3%), NEUTRAL

Model: sklearn GradientBoostingClassifier with 5-fold cross-validation accuracy report

## After training

The ml_inference verdict appears automatically in every `evaluate()` call:
```
[ML_INFERENCE] ML model: UP (p_up=0.72, p_down=0.11, p_neutral=0.17)
```

It participates in the consensus vote with all other strategies. Low-confidence
predictions (probability spread is flat) have low conviction and rarely dominate.

```bash
uv run python -m rh_math.inference --train $ARGUMENTS
```
