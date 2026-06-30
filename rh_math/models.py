"""Core data models for market snapshots and related structures."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional


@dataclass
class MarketSnapshot:
    """A point-in-time snapshot of market data for a single ticker.

    Attributes:
        ticker: Stock ticker symbol (e.g. "NVDA").
        ts: Timestamp of this snapshot (UTC).
        price: Current price at snapshot time.
        volume: Trading volume at snapshot time.
        price_history: List of historical price dicts, oldest first.
            Each dict has keys: ts (ISO str), price (float), volume (int).
        sentiment: Optional sentiment data dict (from info_gathering agent).
        macro: Optional macro context dict (from info_gathering agent).
    """

    ticker: str
    ts: datetime
    price: float
    volume: int
    price_history: list[dict[str, Any]] = field(default_factory=list)
    sentiment: Optional[dict[str, Any]] = None
    macro: Optional[dict[str, Any]] = None


@dataclass
class SignalBundle:
    """Normalized signal output from the math module for a single ticker."""

    ticker: str
    momentum_score: float       # 0.0 (strong sell) to 1.0 (strong buy)
    volatility_score: float     # 0.0 (low vol) to 1.0 (extreme vol)
    sentiment_score: float      # 0.0 (negative) to 1.0 (very positive)
    market_correlation: float   # -1.0 to 1.0
    z_score: float              # raw z-score (price vs rolling mean)
    beta: float                 # raw beta vs SPY proxy
    dominant_signal: str        # 'momentum_up'|'momentum_down'|'reversal'|'overbought'|'oversold'|'neutral'
    explanation: str            # one-sentence plain English summary
    data_quality: str           # 'full' | 'partial' | 'insufficient'
    applied_modules: list[str] = field(default_factory=list)
