"""
Per-strategy tunable parameters.

Each strategy module accepts an optional StrategyConfig so thresholds can be
adjusted without touching logic.  Pass a custom instance to rh_math.strategies.evaluate()
or to individual strategy functions during backtesting or live tuning.

The defaults replicate the hardcoded values from the original implementation so
behaviour is unchanged unless you explicitly override a field.
"""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class StatisticsConfig:
    oversold_z: float = -1.5          # z below this → BUY
    overbought_z: float = 2.0         # z above this → SELL
    sharpe_buy_threshold: float = 0.5  # min Sharpe to trigger mild BUY on positive drift
    sharpe_conviction_scale: float = 3.0  # conviction = sharpe / this


@dataclass
class CalcusConfig:
    inflection_std_mult: float = 0.3   # peak-to-trough must exceed this × σ
    inflection_window: int = 7          # bars to look back for sign reversal
    momentum_conviction_scale: float = 10.0  # BUY/SELL conviction = |mom|/price × this
    momentum_mild_scale: float = 5.0         # mild BUY/SELL conviction scale


@dataclass
class IndicatorConfig:
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    bb_pct_b_buy: float = 0.2     # below this is bullish (near lower band)
    bb_pct_b_sell: float = 0.8    # above this is bearish (near upper band)
    base_conviction: float = 0.5  # conviction floor before RSI/histogram boost


@dataclass
class LinearAlgebraConfig:
    eig_buy_threshold: float = 0.7    # eigenvector score above this → BUY
    eig_hold_threshold: float = 0.3   # below this → HOLD (moves independently)
    conc_sell_threshold: float = 0.8  # concentration above this → SELL


@dataclass
class StrategyConfig:
    """Container for all strategy-module configs. Pass to evaluate() to override defaults."""
    statistics: StatisticsConfig = field(default_factory=StatisticsConfig)
    calculus: CalcusConfig = field(default_factory=CalcusConfig)
    indicators: IndicatorConfig = field(default_factory=IndicatorConfig)
    linear_algebra: LinearAlgebraConfig = field(default_factory=LinearAlgebraConfig)


DEFAULT_CONFIG = StrategyConfig()
