import pytest
from unittest.mock import MagicMock, patch
from agents.arbitrator import Arbitrator, _compute_risk_label, _check_drawdown_limit


def _make_base(config_overrides: dict = {}):
    base = MagicMock()
    base.config = {
        "risk_max_drawdown_pct": 20,
        "risk_max_per_trade_pct": 5,
        "risk_vol_ceiling": 0.85,
        "risk_min_sharpe": 0.5,
        "risk_min_label": "HIGH",
        **config_overrides,
    }
    base.client = MagicMock()
    base.learnings = ""
    base.instructions = ""
    return base


def test_low_risk_trade_approved():
    label = _compute_risk_label(beta=0.3, position_size_pct=0.03, vol_ceiling=0.85, sharpe=1.2, min_sharpe=0.5)
    assert label == "LOW"


def test_medium_risk_trade():
    label = _compute_risk_label(beta=0.6, position_size_pct=0.04, vol_ceiling=0.85, sharpe=0.7, min_sharpe=0.5)
    assert label == "MEDIUM"


def test_high_risk_trade():
    label = _compute_risk_label(beta=0.9, position_size_pct=0.04, vol_ceiling=0.85, sharpe=0.6, min_sharpe=0.5)
    assert label == "HIGH"


def test_blocked_when_vol_ceiling_exceeded():
    label = _compute_risk_label(beta=1.5, position_size_pct=0.06, vol_ceiling=0.85, sharpe=0.8, min_sharpe=0.5)
    assert label == "BLOCKED"


def test_blocked_when_sharpe_too_low():
    label = _compute_risk_label(beta=0.3, position_size_pct=0.03, vol_ceiling=0.85, sharpe=0.2, min_sharpe=0.5)
    assert label == "BLOCKED"


def test_drawdown_limit_blocks_all_when_exceeded():
    blocked = _check_drawdown_limit(
        starting_balance=5000.0, current_balance=3900.0, max_drawdown_pct=20
    )
    assert blocked is True  # 22% drawdown > 20% limit


def test_drawdown_limit_allows_when_within():
    blocked = _check_drawdown_limit(
        starting_balance=5000.0, current_balance=4100.0, max_drawdown_pct=20
    )
    assert blocked is False  # 18% drawdown < 20% limit


def test_label_to_approve_threshold():
    # With RISK_MIN_LABEL=MEDIUM, only LOW and MEDIUM should pass
    from agents.arbitrator import _should_approve
    assert _should_approve("LOW", "MEDIUM") is True
    assert _should_approve("MEDIUM", "MEDIUM") is True
    assert _should_approve("HIGH", "MEDIUM") is False
    assert _should_approve("BLOCKED", "MEDIUM") is False
