"""
Tests for trading guardrails: day-trade block, weekly cap, min_hold_days,
and P&L pairing correctness.
"""
import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone, timedelta, date


# ------------------------------------------------------------------ #
# Helpers
# ------------------------------------------------------------------ #

def _make_arbitrator(config_overrides=None):
    from agents.arbitrator import Arbitrator
    with patch.object(Arbitrator, "__init__", lambda self: None):
        agent = Arbitrator()
    agent.client = MagicMock()
    agent.learnings = ""
    agent.instructions = ""
    agent.config = {
        "risk_max_drawdown_pct": 20,
        "risk_max_per_trade_pct": 5,
        "risk_vol_ceiling": 0.85,
        "risk_min_sharpe": 0.5,
        "risk_min_label": "HIGH",
        "avoid_day_trading": True,
        "max_trades_per_week": 5,
        "min_hold_days": 1,
    }
    if config_overrides:
        agent.config.update(config_overrides)
    return agent


def _make_monitor(config_overrides=None):
    from agents.monitor import Monitor
    with patch.object(Monitor, "__init__", lambda self: None):
        agent = Monitor()
    agent.client = MagicMock()
    agent.learnings = ""
    agent.instructions = ""
    agent.config = {
        "risk_max_per_trade_pct": 5,
        "min_hold_days": 1,
    }
    if config_overrides:
        agent.config.update(config_overrides)
    return agent


# ------------------------------------------------------------------ #
# Arbitrator: day-trade block
# ------------------------------------------------------------------ #

def _stub_query(client, data):
    """Wire the full fluent query chain so that .execute() returns the given data."""
    execute_result = MagicMock(data=data, count=len(data))
    # MagicMock auto-chains attribute access, so any depth of .foo.bar works
    # as long as the terminal .execute() is set.
    terminal = MagicMock()
    terminal.execute.return_value = execute_result
    # Make every method return terminal so the chain terminates correctly
    terminal.eq.return_value = terminal
    terminal.gte.return_value = terminal
    terminal.lte.return_value = terminal
    terminal.in_.return_value = terminal
    terminal.is_.return_value = terminal
    terminal.order.return_value = terminal
    terminal.limit.return_value = terminal
    terminal.select.return_value = terminal
    table_mock = MagicMock()
    table_mock.select.return_value = terminal
    table_mock.insert.return_value = terminal
    table_mock.update.return_value = terminal
    client.table.return_value = table_mock
    return execute_result


class TestDayTradeBlock:
    def test_opposing_trade_same_day_blocked(self):
        agent = _make_arbitrator()
        _stub_query(agent.client, [{"action": "BUY"}])
        trade = {"ticker": "AAPL", "action": "SELL"}
        assert agent._is_day_trade("session-1", trade) is True

    def test_same_direction_trade_not_blocked(self):
        agent = _make_arbitrator()
        _stub_query(agent.client, [{"action": "BUY"}])
        trade = {"ticker": "AAPL", "action": "BUY"}
        assert agent._is_day_trade("session-1", trade) is False

    def test_no_existing_trades_not_blocked(self):
        agent = _make_arbitrator()
        _stub_query(agent.client, [])
        trade = {"ticker": "AAPL", "action": "SELL"}
        assert agent._is_day_trade("session-1", trade) is False


# ------------------------------------------------------------------ #
# Arbitrator: weekly cap
# ------------------------------------------------------------------ #

class TestWeeklyCap:
    def _stub_count(self, agent, n):
        result = MagicMock(count=n)
        terminal = MagicMock()
        terminal.execute.return_value = result
        terminal.eq.return_value = terminal
        terminal.gte.return_value = terminal
        terminal.select.return_value = terminal
        agent.client.table.return_value.select.return_value = terminal

    def test_weekly_cap_blocks_when_reached(self):
        agent = _make_arbitrator({"max_trades_per_week": 3})
        self._stub_count(agent, 3)
        count = agent._count_approved_this_week("session-1")
        assert count >= agent.config["max_trades_per_week"]

    def test_weekly_cap_allows_when_under(self):
        agent = _make_arbitrator({"max_trades_per_week": 5})
        self._stub_count(agent, 2)
        count = agent._count_approved_this_week("session-1")
        assert count < agent.config["max_trades_per_week"]

    def test_drawdown_takes_precedence_over_weekly_cap(self):
        """Drawdown check runs first in the loop; weekly cap is secondary."""
        from agents.arbitrator import _check_drawdown_limit
        # If drawdown is exceeded, we block regardless of weekly cap
        assert _check_drawdown_limit(5000.0, 3500.0, 20) is True  # 30% drawdown


# ------------------------------------------------------------------ #
# Monitor: min_hold_days
# ------------------------------------------------------------------ #

class TestMinHoldDays:
    def test_sell_blocked_when_hold_period_not_satisfied(self):
        agent = _make_monitor({"min_hold_days": 3})
        _stub_query(agent.client, [])
        assert agent._hold_period_satisfied("session-1", "AAPL") is False

    def test_sell_allowed_when_hold_period_satisfied(self):
        agent = _make_monitor({"min_hold_days": 1})
        _stub_query(agent.client, [{"ts": "2026-01-01T00:00:00+00:00"}])
        assert agent._hold_period_satisfied("session-1", "AAPL") is True

    def test_hold_period_zero_always_allows(self):
        agent = _make_monitor({"min_hold_days": 0})
        # With min_hold_days=0 the check returns True immediately (no DB call needed)
        assert agent._hold_period_satisfied("session-1", "AAPL") is True


# ------------------------------------------------------------------ #
# Progress: P&L pairing (FIFO)
# ------------------------------------------------------------------ #

class TestPnlPairing:
    def _make_progress(self):
        from agents.progress import Progress
        with patch.object(Progress, "__init__", lambda self: None):
            agent = Progress()
        agent.config = {}
        return agent

    def test_matched_buy_sell_profit(self):
        agent = self._make_progress()
        trades = [
            {"ticker": "AAPL", "action": "BUY",  "shares": 10, "price": 100.0, "ts": "2026-01-01"},
            {"ticker": "AAPL", "action": "SELL", "shares": 10, "price": 120.0, "ts": "2026-01-10"},
        ]
        pnl, wins, losses = agent._compute_pnl(trades)
        assert abs(pnl - 200.0) < 0.01  # (120-100)*10 = 200
        assert wins == 1
        assert losses == 0

    def test_matched_buy_sell_loss(self):
        agent = self._make_progress()
        trades = [
            {"ticker": "AAPL", "action": "BUY",  "shares": 5, "price": 150.0, "ts": "2026-01-01"},
            {"ticker": "AAPL", "action": "SELL", "shares": 5, "price": 130.0, "ts": "2026-01-05"},
        ]
        pnl, wins, losses = agent._compute_pnl(trades)
        assert abs(pnl - (-100.0)) < 0.01  # (130-150)*5 = -100
        assert wins == 0
        assert losses == 1

    def test_unmatched_buy_zero_pnl(self):
        """Open position with no SELL contributes zero realized P&L."""
        agent = self._make_progress()
        trades = [
            {"ticker": "AAPL", "action": "BUY",  "shares": 10, "price": 100.0, "ts": "2026-01-01"},
        ]
        pnl, wins, losses = agent._compute_pnl(trades)
        assert pnl == 0.0
        assert wins == 0
        assert losses == 0

    def test_fifo_ordering_multiple_buys(self):
        """FIFO: first BUY at 100 pairs with SELL, not the second BUY at 90."""
        agent = self._make_progress()
        trades = [
            {"ticker": "AAPL", "action": "BUY",  "shares": 5, "price": 100.0, "ts": "2026-01-01"},
            {"ticker": "AAPL", "action": "BUY",  "shares": 5, "price":  90.0, "ts": "2026-01-02"},
            {"ticker": "AAPL", "action": "SELL", "shares": 5, "price": 110.0, "ts": "2026-01-10"},
        ]
        pnl, wins, losses = agent._compute_pnl(trades)
        # FIFO: SELL pairs with first BUY@100 → (110-100)*5 = 50
        assert abs(pnl - 50.0) < 0.01
        assert wins == 1

    def test_multiple_tickers_independent(self):
        agent = self._make_progress()
        trades = [
            {"ticker": "AAPL", "action": "BUY",  "shares": 10, "price": 100.0, "ts": "2026-01-01"},
            {"ticker": "NVDA", "action": "BUY",  "shares": 2,  "price": 500.0, "ts": "2026-01-01"},
            {"ticker": "AAPL", "action": "SELL", "shares": 10, "price": 110.0, "ts": "2026-01-10"},
            {"ticker": "NVDA", "action": "SELL", "shares": 2,  "price": 480.0, "ts": "2026-01-10"},
        ]
        pnl, wins, losses = agent._compute_pnl(trades)
        # AAPL: +100, NVDA: -40 → net +60
        assert abs(pnl - 60.0) < 0.01
        assert wins == 1
        assert losses == 1

    def test_empty_trades_zero(self):
        agent = self._make_progress()
        pnl, wins, losses = agent._compute_pnl([])
        assert pnl == 0.0
        assert wins == 0
        assert losses == 0
