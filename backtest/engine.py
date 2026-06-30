"""
Backtesting engine: replays historical data through the signal pipeline day-by-day.
Each trading day it:
  1. Loads OHLCV history up to that date
  2. Computes signals (statistics + calculus + LA + indicators)
  3. Generates mock trades according to the strategy config
  4. Applies risk gate (arbitrator logic)
  5. Simulates P&L based on next-day open price
Stores all trades and final stats into rht_backtest_runs + rht_backtest_trades.
"""
import os
import json
from datetime import date, timedelta
from typing import Any
from dotenv import load_dotenv
from supabase import create_client

from rh_math.models import MarketSnapshot
from rh_math.signals import compute as compute_signals
from rh_math.indicators import compute_indicators, MINIMUM_DAYS as IND_MIN
from agents.arbitrator import _compute_risk_label, _should_approve


# Strategy config keys used during replay
DEFAULT_STRATEGY = {
    "risk_max_drawdown_pct": 20.0,
    "risk_max_per_trade_pct": 5.0,
    "risk_vol_ceiling": 0.85,
    "risk_min_sharpe": 0.5,
    "risk_min_label": "HIGH",
    "buy_momentum_threshold": 0.55,
    "sell_momentum_threshold": 0.35,
}


class BacktestEngine:
    def __init__(self, client=None):
        if client is None:
            load_dotenv()
            client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
        self.client = client

    def run(
        self,
        name: str,
        tickers: list[str],
        start: date,
        end: date,
        starting_balance: float = 5000.0,
        strategy: dict | None = None,
        description: str = "",
    ) -> str:
        """
        Execute a backtest. Returns the run_id.
        """
        config = {**DEFAULT_STRATEGY, **(strategy or {})}

        run_id = self._create_run(name, description, tickers, start, end, starting_balance, config)
        self._mark_status(run_id, "running")

        try:
            stats = self._replay(run_id, tickers, start, end, starting_balance, config)
            self._finalize_run(run_id, stats)
            self._mark_status(run_id, "complete")
            print(f"[backtest] Run '{name}' complete. Return: {stats['total_return_pct']:.2f}%")
        except Exception as exc:
            self.client.table("rht_backtest_runs").update({
                "status": "failed",
                "error_message": str(exc),
            }).eq("id", run_id).execute()
            raise

        return run_id

    # ------------------------------------------------------------------ #
    # Internal replay loop
    # ------------------------------------------------------------------ #

    def _replay(
        self,
        run_id: str,
        tickers: list[str],
        start: date,
        end: date,
        starting_balance: float,
        config: dict,
    ) -> dict:
        balance = starting_balance
        peak_balance = starting_balance
        positions: dict[str, dict] = {}  # ticker → {shares, cost_basis}
        total_trades = approved = blocked = 0
        pnl_list: list[float] = []

        trading_days = self._get_trading_days(tickers, start, end)

        for i, today in enumerate(trading_days):
            # Close positions opened yesterday using today's open price
            if i > 0:
                yesterday = trading_days[i - 1]
                balance, closed_pnl = self._close_positions(
                    run_id, positions, tickers, today, yesterday, balance, config
                )
                pnl_list.extend(closed_pnl)

            # Check drawdown
            if balance < peak_balance:
                drawdown = (peak_balance - balance) / peak_balance * 100
                if drawdown > config["risk_max_drawdown_pct"]:
                    print(f"[backtest] Drawdown limit hit on {today}. Stopping.")
                    break
            peak_balance = max(peak_balance, balance)

            # Generate signals and trades for today
            all_snaps = {
                t: self._build_snapshots(t, today, lookback_days=60)
                for t in tickers
            }

            for ticker in tickers:
                snaps = all_snaps.get(ticker, [])
                if not snaps:
                    continue

                bundle = compute_signals(ticker, snaps, all_snaps)
                if bundle.data_quality == "insufficient":
                    continue

                # Compute indicator scores if enough data
                prices = [e["price"] for e in (snaps[-1].price_history or [])]
                indicators = {}
                if len(prices) >= IND_MIN:
                    try:
                        indicators = compute_indicators(prices)
                    except Exception:
                        pass

                action = self._decide_action(bundle, config)
                if action is None:
                    continue

                position_size_pct = config["risk_max_per_trade_pct"] / 100
                label = _compute_risk_label(
                    beta=max(bundle.beta, 0.5),  # treat unknown beta as market-neutral
                    position_size_pct=position_size_pct,
                    vol_ceiling=config["risk_vol_ceiling"],
                    sharpe=bundle.momentum_score,  # use momentum as sharpe proxy in backtest
                    min_sharpe=config["risk_min_sharpe"] / 10,  # rescale for [0,1] momentum
                )
                approved_trade = _should_approve(label, config["risk_min_label"]) and label != "BLOCKED"

                today_row = self._get_historical_row(ticker, today)
                if not today_row:
                    continue

                price = float(today_row["close"])
                max_trade_value = balance * position_size_pct
                shares = round(max_trade_value / price, 4) if price > 0 else 0
                if shares <= 0:
                    continue

                total_trades += 1
                trade_status = "approved" if approved_trade else "blocked"

                self.client.table("rht_backtest_trades").insert({
                    "run_id": run_id,
                    "ticker": ticker,
                    "date": today.isoformat(),
                    "action": action,
                    "shares": shares,
                    "price": price,
                    "signal_scores": {
                        "momentum_score": bundle.momentum_score,
                        "z_score": bundle.z_score,
                        "dominant_signal": bundle.dominant_signal,
                        "sentiment_score": bundle.sentiment_score,
                    },
                    "indicator_scores": indicators if indicators else None,
                    "risk_label": label,
                    "status": trade_status,
                    "rationale": bundle.explanation,
                }).execute()

                if approved_trade:
                    approved += 1
                    if action == "BUY":
                        cost = shares * price
                        if cost <= balance:
                            balance -= cost
                            positions[ticker] = {
                                "shares": shares,
                                "cost_basis": price,
                                "trade_id": None,
                                "open_date": today,
                            }
                else:
                    blocked += 1

        # Close any remaining open positions at end-date price
        if trading_days:
            last_day = trading_days[-1]
            balance, final_pnl = self._close_positions(
                run_id, positions, tickers, last_day, last_day, balance, config
            )
            pnl_list.extend(final_pnl)

        wins = [p for p in pnl_list if p > 0]
        total_return_pct = (balance - starting_balance) / starting_balance * 100
        max_dd = self._compute_max_drawdown(run_id)

        return {
            "final_balance": balance,
            "total_return_pct": total_return_pct,
            "win_rate_pct": (len(wins) / len(pnl_list) * 100) if pnl_list else 0.0,
            "max_drawdown_pct": max_dd,
            "total_trades": total_trades,
            "approved_trades": approved,
            "blocked_trades": blocked,
        }

    def _close_positions(
        self,
        run_id: str,
        positions: dict,
        tickers: list[str],
        sell_date: date,
        open_date: date,
        balance: float,
        config: dict,
    ) -> tuple[float, list[float]]:
        """Close all open positions using sell_date close price. Returns updated balance + P&L list."""
        pnl_list = []
        to_close = list(positions.keys())
        for ticker in to_close:
            pos = positions[ticker]
            row = self._get_historical_row(ticker, sell_date)
            if not row:
                continue
            sell_price = float(row["close"])
            pnl = (sell_price - pos["cost_basis"]) * pos["shares"]
            balance += sell_price * pos["shares"]
            pnl_list.append(pnl)

            # Update the original trade record with P&L
            self.client.table("rht_backtest_trades").update({"pnl": round(pnl, 2)}).eq(
                "run_id", run_id
            ).eq("ticker", ticker).eq("date", pos["open_date"].isoformat()).eq("action", "BUY").execute()

            del positions[ticker]

        return balance, pnl_list

    def _decide_action(self, bundle, config: dict) -> str | None:
        if bundle.momentum_score >= config["buy_momentum_threshold"] and bundle.sentiment_score >= 0.5:
            return "BUY"
        if bundle.momentum_score <= config["sell_momentum_threshold"]:
            return "SELL"
        return None

    def _get_trading_days(self, tickers: list[str], start: date, end: date) -> list[date]:
        """Return sorted list of dates with data for at least one ticker."""
        result = (
            self.client.table("rht_historical_data")
            .select("date")
            .in_("ticker", tickers)
            .gte("date", start.isoformat())
            .lte("date", end.isoformat())
            .execute()
        )
        days = sorted({row["date"] for row in (result.data or [])})
        return [date.fromisoformat(d) for d in days]

    def _build_snapshots(self, ticker: str, as_of: date, lookback_days: int = 60) -> list[MarketSnapshot]:
        """Build a single MarketSnapshot with price_history up to as_of."""
        lookback_start = as_of - timedelta(days=lookback_days + 30)  # extra buffer for weekends
        result = (
            self.client.table("rht_historical_data")
            .select("date,close,volume,news,macro")
            .eq("ticker", ticker)
            .gte("date", lookback_start.isoformat())
            .lte("date", as_of.isoformat())
            .order("date")
            .limit(lookback_days)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return []

        price_history = [{"price": float(r["close"]), "volume": int(r["volume"] or 0)} for r in rows]
        latest = rows[-1]
        news = latest.get("news") or []
        if isinstance(news, str):
            news = json.loads(news)

        sentiment = None
        if news:
            scores = [n.get("sentiment_score", 0.5) for n in news]
            avg = sum(scores) / len(scores) if scores else 0.5
            sentiment = {"reddit_score": avg, "x_score": avg}

        from datetime import datetime, timezone
        return [MarketSnapshot(
            ticker=ticker,
            ts=datetime.fromisoformat(latest["date"]).replace(tzinfo=timezone.utc),
            price=float(latest["close"]),
            volume=int(latest["volume"] or 0),
            price_history=price_history,
            sentiment=sentiment,
            macro=latest.get("macro"),
        )]

    def _get_historical_row(self, ticker: str, day: date) -> dict | None:
        result = (
            self.client.table("rht_historical_data")
            .select("close,open,volume")
            .eq("ticker", ticker)
            .eq("date", day.isoformat())
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    def _create_run(self, name, description, tickers, start, end, balance, config) -> str:
        result = self.client.table("rht_backtest_runs").insert({
            "name": name,
            "description": description,
            "tickers": tickers,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "starting_balance": balance,
            "strategy_config": config,
        }).execute()
        return result.data[0]["id"]

    def _mark_status(self, run_id: str, status: str):
        self.client.table("rht_backtest_runs").update({"status": status}).eq("id", run_id).execute()

    def _finalize_run(self, run_id: str, stats: dict):
        self.client.table("rht_backtest_runs").update({
            "final_balance": stats["final_balance"],
            "total_return_pct": stats["total_return_pct"],
            "win_rate_pct": stats["win_rate_pct"],
            "max_drawdown_pct": stats["max_drawdown_pct"],
            "total_trades": stats["total_trades"],
            "approved_trades": stats["approved_trades"],
            "blocked_trades": stats["blocked_trades"],
        }).eq("id", run_id).execute()

    def _compute_max_drawdown(self, run_id: str) -> float:
        """Compute max drawdown from approved BUY trades with P&L in the run."""
        result = (
            self.client.table("rht_backtest_trades")
            .select("pnl")
            .eq("run_id", run_id)
            .eq("action", "BUY")
            .eq("status", "approved")
            .execute()
        )
        trades = result.data or []
        if not trades:
            return 0.0
        cum = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in trades:
            pnl = float(t["pnl"] or 0)
            cum += pnl
            peak = max(peak, cum)
            dd = (peak - cum) / peak * 100 if peak > 0 else 0
            max_dd = max(max_dd, dd)
        return round(max_dd, 4)
