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


