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
    momentum_min: float = 0.005              # ignore momentum signals below this magnitude
    acceleration_weight: float = 1.0         # weight of 2nd derivative on final conviction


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
class SentimentConfig:
    buy_floor: float = 0.52      # min sentiment score to allow BUY
    sell_ceiling: float = 0.48   # max sentiment score to allow SELL
    neutral_band: float = 0.10   # ± this around 0.5 = no signal


@dataclass
class PortfolioConfig:
    max_positions: int = 15          # max concurrent holdings
    position_size_mode: int = 0      # 0=fixed%, 1=Kelly, 2=vol-parity


@dataclass
class StrategyConfig:
    """Container for all strategy-module configs. Pass to evaluate() to override defaults."""
    statistics: StatisticsConfig = field(default_factory=StatisticsConfig)
    calculus: CalcusConfig = field(default_factory=CalcusConfig)
    indicators: IndicatorConfig = field(default_factory=IndicatorConfig)
    linear_algebra: LinearAlgebraConfig = field(default_factory=LinearAlgebraConfig)
    sentiment: SentimentConfig = field(default_factory=SentimentConfig)
    portfolio: PortfolioConfig = field(default_factory=PortfolioConfig)


DEFAULT_CONFIG = StrategyConfig()


def config_from_dict(d: dict) -> StrategyConfig:
    """
    Build a StrategyConfig from a flat strategy dict (as stored in rht_backtest_runs).
    Keys match those in simulator.PARAM_BOUNDS / simulator.BASE_STRATEGY.
    Unknown keys are silently ignored.
    """
    return StrategyConfig(
        statistics=StatisticsConfig(
            oversold_z=float(d.get("z_score_buy_threshold", -1.5)),
            overbought_z=float(d.get("z_score_sell_threshold", 2.0)),
            sharpe_buy_threshold=float(d.get("risk_min_sharpe", 0.5)),
        ),
        calculus=CalcusConfig(
            momentum_min=float(d.get("momentum_min", 0.005)),
            acceleration_weight=float(d.get("acceleration_weight", 1.0)),
        ),
        indicators=IndicatorConfig(
            rsi_oversold=float(d.get("rsi_oversold", 30.0)),
            rsi_overbought=float(d.get("rsi_overbought", 70.0)),
            bb_pct_b_buy=float(d.get("bb_entry_pct_b", 0.2)),
            bb_pct_b_sell=float(d.get("bb_exit_pct_b", 0.8)),
        ),
        sentiment=SentimentConfig(
            buy_floor=float(d.get("sentiment_buy_floor", 0.52)),
            sell_ceiling=float(d.get("sentiment_sell_ceiling", 0.48)),
        ),
        portfolio=PortfolioConfig(
            max_positions=int(d.get("max_positions", 15)),
            position_size_mode=int(d.get("position_size_mode", 0)),
        ),
    )
