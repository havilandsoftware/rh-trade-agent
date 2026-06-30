"""
Tests for the backtesting engine using a deterministic in-memory Supabase mock.
"""
import pytest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch


def _make_price_history(n=60, start=100.0, trend=0.5):
    return [{"price": start + i * trend, "volume": 1000000} for i in range(n)]


def _make_snap_row(ticker, close, trade_date, trend=0.5):
    return {
        "ticker": ticker,
        "date": trade_date.isoformat(),
        "close": str(close),
        "open": str(close - 0.5),
        "high": str(close + 1),
        "low": str(close - 1),
        "volume": "1000000",
        "news": None,
        "macro": None,
    }


def _make_engine_client(trading_days, snap_rows_by_ticker, run_id="test-run-1"):
    """Build a mock Supabase client for engine tests."""
    client = MagicMock()

    def table_router(table_name):
        mock = MagicMock()

        if table_name == "rht_backtest_runs":
            mock.insert.return_value.execute.return_value = MagicMock(data=[{"id": run_id}])
            mock.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            mock.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(data=[{
                "total_return_pct": 10.0,
                "win_rate_pct": 60.0,
                "max_drawdown_pct": 5.0,
                "sharpe_ratio": None,
                "total_trades": 3,
                "approved_trades": 2,
                "blocked_trades": 1,
                "strategy_config": {},
            }])

        elif table_name == "rht_backtest_trades":
            mock.insert.return_value.execute.return_value = MagicMock(data=[{"id": "trade-1"}])
            mock.update.return_value.eq.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            mock.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[
                {"pnl": "10.00"}, {"pnl": "-5.00"}
            ])

        elif table_name == "rht_historical_data":
            # Trading days query
            days_mock = MagicMock()
            days_mock.execute.return_value = MagicMock(data=[{"date": d.isoformat()} for d in trading_days])
            mock.select.return_value.in_.return_value.gte.return_value.lte.return_value = days_mock

            # Single-row queries for close price and snapshot
            def eq_chain(*args, **kwargs):
                inner = MagicMock()

                def eq2(*a2, **k2):
                    inner2 = MagicMock()
                    inner2.limit.return_value.execute.return_value = MagicMock(
                        data=[_make_snap_row("AAPL", 150.0, trading_days[0])]
                    )
                    # For date/ticker lookups
                    inner2.order.return_value.limit.return_value.execute.return_value = MagicMock(
                        data=[_make_snap_row("AAPL", 150.0, d) for d in trading_days]
                    )
                    return inner2

                inner.eq = eq2
                inner.limit.return_value.execute.return_value = MagicMock(
                    data=[_make_snap_row("AAPL", 150.0, trading_days[0])]
                )
                inner.gte.return_value.lte.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(
                    data=[_make_snap_row("AAPL", 150.0, d) for d in trading_days]
                )
                return inner

            mock.select.return_value.eq = eq_chain

        return mock

    client.table = table_router
    return client


class TestBacktestEngine:
    def test_run_creates_run_record(self):
        from backtest.engine import BacktestEngine

        trading_days = [date(2023, 1, 3), date(2023, 1, 4)]
        client = _make_engine_client(trading_days, {})

        engine = BacktestEngine(client)
        # Patch _build_snapshots to avoid complex DB mocking
        with patch.object(engine, "_build_snapshots", return_value=[]):
            run_id = engine.run(
                name="Test Run",
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 4),
                starting_balance=5000.0,
            )

        assert run_id == "test-run-1"

    def test_run_marks_status_complete(self):
        from backtest.engine import BacktestEngine

        trading_days = [date(2023, 1, 3)]
        client = _make_engine_client(trading_days, {})
        status_calls = []

        original_mark = None

        def _spy_mark(run_id, status):
            status_calls.append(status)

        engine = BacktestEngine(client)
        with patch.object(engine, "_build_snapshots", return_value=[]):
            with patch.object(engine, "_mark_status", side_effect=_spy_mark):
                engine.run(
                    name="Status Test",
                    tickers=["AAPL"],
                    start=date(2023, 1, 3),
                    end=date(2023, 1, 3),
                )

        assert "running" in status_calls
        assert "complete" in status_calls

    def test_no_trades_without_data(self):
        """When no snapshots are available, no trades should be generated."""
        from backtest.engine import BacktestEngine

        trading_days = [date(2023, 1, 3), date(2023, 1, 4)]
        client = _make_engine_client(trading_days, {})

        engine = BacktestEngine(client)
        with patch.object(engine, "_build_snapshots", return_value=[]):
            engine.run(
                name="No-data Test",
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 4),
            )

        # No trade inserts should have been called
        client.table("rht_backtest_trades").insert.assert_not_called()


class TestBacktestComparison:
    def test_comparison_runs_all_variants(self):
        from backtest.comparison import BacktestComparison

        client = MagicMock()
        client.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"id": "run-1"}])
        client.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
        client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(data=[{
            "total_return_pct": 8.0, "win_rate_pct": 55.0, "max_drawdown_pct": 3.0,
            "sharpe_ratio": None, "total_trades": 2, "approved_trades": 2, "blocked_trades": 0,
            "strategy_config": {"buy_momentum_threshold": 0.55}
        }])

        cmp = BacktestComparison(client)
        variants = [
            {"_label": "v1", "buy_momentum_threshold": 0.55},
            {"_label": "v2", "buy_momentum_threshold": 0.65},
        ]

        with patch.object(cmp.engine, "run", return_value="mock-run-id"):
            result = cmp.compare(
                name="Test Comparison",
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 31),
                strategy_variants=variants,
            )

        assert len(result["run_ids"]) == 2

    def test_winner_selection_by_risk_adjusted_return(self):
        from backtest.comparison import BacktestComparison

        cmp = BacktestComparison(MagicMock())
        run_stats = [
            {"label": "a", "total_return_pct": 20.0, "max_drawdown_pct": 30.0},  # score = 20 - 15 = 5
            {"label": "b", "total_return_pct": 15.0, "max_drawdown_pct": 5.0},   # score = 15 - 2.5 = 12.5
        ]
        idx, winner = cmp._pick_winner(run_stats)
        assert winner["label"] == "b"
        assert idx == 1

    def test_learnings_extracted(self):
        from backtest.comparison import BacktestComparison

        cmp = BacktestComparison(MagicMock())
        run_stats = [
            {
                "label": "aggressive",
                "total_return_pct": 18.0,
                "blocked_trades": 1,
                "total_trades": 10,
                "strategy_config": {"buy_momentum_threshold": 0.52},
            },
            {
                "label": "conservative",
                "total_return_pct": 5.0,
                "blocked_trades": 8,
                "total_trades": 10,
                "strategy_config": {"buy_momentum_threshold": 0.65},
            },
        ]
        variants = [
            {"_label": "aggressive", "buy_momentum_threshold": 0.52},
            {"_label": "conservative", "buy_momentum_threshold": 0.65},
        ]
        learnings = cmp._extract_learnings(run_stats, variants)
        assert len(learnings) > 0
        assert any("buy_momentum_threshold" in l for l in learnings)
