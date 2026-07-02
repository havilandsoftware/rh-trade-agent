"""
Backtesting engine: replays historical data through the signal pipeline day-by-day.
Each trading day it:
  1. Loads OHLCV history up to that date
  2. Runs all applicable strategies via evaluate() (same path as live Monitor)
  3. Applies risk gate (arbitrator logic) including Sharpe check
  4. Manages positions across multiple days — only closes on explicit SELL signal
     or end-of-run forced close (not automatically every night)
Stores all trades and final stats into rht_backtest_runs + rht_backtest_trades.
"""
import os
import json
from datetime import date, timedelta
from dotenv import load_dotenv
from supabase import create_client

from rh_math.models import MarketSnapshot
from rh_math.strategies import evaluate, MultiStrategyBundle
from rh_math.config import config_from_dict
from agents.arbitrator import _compute_risk_label, _should_approve


# Strategy config keys used during replay
DEFAULT_STRATEGY = {
    "risk_max_drawdown_pct": 20.0,
    "risk_max_per_trade_pct": 5.0,
    "risk_vol_ceiling": 0.85,
    "risk_min_sharpe": 0.5,
    "risk_min_label": "HIGH",
    # Minimum conviction required from the dominant strategy to act
    "min_buy_conviction": 0.3,
    "min_sell_strategies": 1,
    # Minimum days to hold before a SELL signal is acted on.
    # 0 = sell any day; 365 = only close positions after 1 year (LT tax rate).
    "min_hold_days": 0,
}


class BacktestEngine:
    def __init__(self, client=None):
        if client is None:
            load_dotenv()
            client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
        self.client = client
        # In-memory cache: {ticker: {date_str: row_dict}} populated by warm_cache()
        self._ohlcv_cache: dict[str, dict[str, dict]] = {}
        self._sentiment_cache: dict[str, dict[str, float]] = {}

    def warm_cache(self, tickers: list[str], start: date, end: date):
        """
        Pre-load all OHLCV rows and sentiment scores for the full date range into memory.
        Eliminates per-day DB queries during replay — a 20-ticker 3-year run goes from
        ~15,000 DB calls down to ~20 (one bulk fetch per ticker).
        """
        from datetime import datetime, timezone
        lookback_start = start - timedelta(days=90)  # buffer for 60-day lookback window

        self._ohlcv_cache = {}
        self._sentiment_cache = {}

        for ticker in tickers:
            # Bulk-fetch all OHLCV rows for the entire range
            rows = []
            page_size = 1000
            offset = 0
            while True:
                result = (
                    self.client.table("rht_historical_data")
                    .select("date,open,close,volume,news,macro")
                    .eq("ticker", ticker)
                    .gte("date", lookback_start.isoformat())
                    .lte("date", end.isoformat())
                    .order("date")
                    .limit(page_size)
                    .offset(offset)
                    .execute()
                )
                batch = result.data or []
                rows.extend(batch)
                if len(batch) < page_size:
                    break
                offset += page_size

            self._ohlcv_cache[ticker] = {r["date"]: r for r in rows}

            # Bulk-fetch sentiment
            sent_rows = []
            offset = 0
            while True:
                result = (
                    self.client.table("rht_sentiment_cache")
                    .select("date,score")
                    .eq("ticker", ticker)
                    .gte("date", lookback_start.isoformat())
                    .lte("date", end.isoformat())
                    .limit(page_size)
                    .offset(offset)
                    .execute()
                )
                batch = result.data or []
                sent_rows.extend(batch)
                if len(batch) < page_size:
                    break
                offset += page_size

            self._sentiment_cache[ticker] = {r["date"]: float(r["score"]) for r in sent_rows}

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
        min_hold_days = int(config.get("min_hold_days", 0))

        for i, today in enumerate(trading_days):
            # Check drawdown (on current mark-to-market value of positions + cash)
            marked_value = balance
            for ticker, pos in positions.items():
                row = self._get_historical_row(ticker, today)
                if row:
                    marked_value += float(row["close"]) * pos["shares"]

            if marked_value < peak_balance:
                drawdown = (peak_balance - marked_value) / peak_balance * 100
                if drawdown > config["risk_max_drawdown_pct"]:
                    print(f"[backtest] Drawdown limit hit on {today}. Stopping.")
                    break
            peak_balance = max(peak_balance, marked_value)

            # Write daily snapshot (time-series for equity curve + macro context)
            self._write_daily_snapshot(run_id, today, balance, marked_value, positions, tickers)

            # Generate signals and trades for today
            all_snaps = {
                t: self._build_snapshots(t, today, lookback_days=60)
                for t in tickers
            }

            for ticker in tickers:
                snaps = all_snaps.get(ticker, [])
                if not snaps:
                    continue

                strategy_cfg = config_from_dict(config)
                bundle = evaluate(ticker, snaps, all_snaps, config=strategy_cfg)
                if not bundle.verdicts:
                    continue

                action = self._decide_action(bundle, config)
                if action is None:
                    continue

                # Extract Sharpe from the statistics verdict — None means block
                sharpe = self._extract_sharpe(bundle)
                if sharpe is None:
                    continue
                beta = self._extract_beta(bundle)

                position_size_pct = config["risk_max_per_trade_pct"] / 100
                label = _compute_risk_label(
                    beta=max(beta, 0.5),
                    position_size_pct=position_size_pct,
                    vol_ceiling=config["risk_vol_ceiling"],
                    sharpe=sharpe,
                    min_sharpe=config["risk_min_sharpe"],
                )
                approved_trade = _should_approve(label, config["risk_min_label"]) and label != "BLOCKED"

                today_row = self._get_historical_row(ticker, today)
                if not today_row:
                    continue

                price = float(today_row["close"])

                if approved_trade:
                    approved += 1
                    if action == "BUY" and ticker not in positions:
                        # Only enter if we don't already hold this ticker
                        max_trade_value = balance * position_size_pct
                        shares = round(max_trade_value / price, 4) if price > 0 else 0
                        if shares <= 0:
                            continue
                        cost = shares * price
                        if cost > balance:
                            continue
                        total_trades += 1
                        dominant = next(
                            (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                            bundle.verdicts[0],
                        )
                        insert_result = self.client.table("rht_backtest_trades").insert({
                            "run_id": run_id,
                            "ticker": ticker,
                            "date": today.isoformat(),
                            "action": "BUY",
                            "shares": shares,
                            "price": price,
                            "signal_scores": {
                                "dominant_action": bundle.dominant_action,
                                "dominant_strategy": bundle.dominant_strategy,
                                "watchlist_score": bundle.watchlist_score,
                                "buy_count": bundle.buy_count,
                                "sell_count": bundle.sell_count,
                                "sharpe": sharpe,
                                "beta": beta,
                            },
                            "risk_label": label,
                            "status": "approved",
                            "rationale": dominant.rationale,
                        }).execute()
                        balance -= cost
                        trade_id = insert_result.data[0]["id"] if insert_result.data else None
                        positions[ticker] = {
                            "shares": shares,
                            "cost_basis": price,
                            "trade_id": trade_id,
                            "open_date": today,
                        }
                    elif action == "SELL" and ticker in positions:
                        # Enforce minimum hold period before selling
                        pos = positions[ticker]
                        hold_days = (today - pos["open_date"]).days
                        if hold_days < min_hold_days:
                            # Signal blocked by hold gate — log but don't close
                            total_trades += 1
                            blocked += 1
                            continue
                        pnl = (price - pos["cost_basis"]) * pos["shares"]
                        balance += price * pos["shares"]
                        pnl_list.append(pnl)
                        tax_treatment = "long_term" if hold_days >= 365 else "short_term"
                        total_trades += 1
                        dominant = next(
                            (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                            bundle.verdicts[0],
                        )
                        self.client.table("rht_backtest_trades").insert({
                            "run_id": run_id,
                            "ticker": ticker,
                            "date": today.isoformat(),
                            "action": "SELL",
                            "shares": pos["shares"],
                            "price": price,
                            "pnl": round(pnl, 2),
                            "hold_days": hold_days,
                            "tax_treatment": tax_treatment,
                            "signal_scores": {
                                "dominant_action": bundle.dominant_action,
                                "dominant_strategy": bundle.dominant_strategy,
                                "watchlist_score": bundle.watchlist_score,
                                "buy_count": bundle.buy_count,
                                "sell_count": bundle.sell_count,
                                "sharpe": sharpe,
                                "beta": beta,
                            },
                            "risk_label": label,
                            "status": "approved",
                            "rationale": dominant.rationale,
                        }).execute()
                        if pos.get("trade_id"):
                            self.client.table("rht_backtest_trades").update({
                                "pnl": round(pnl, 2),
                                "hold_days": hold_days,
                                "tax_treatment": tax_treatment,
                            }).eq("id", pos["trade_id"]).execute()
                        del positions[ticker]
                    else:
                        # BUY when already holding, or SELL when not holding — skip
                        pass
                else:
                    total_trades += 1
                    blocked += 1
                    shares = round(balance * position_size_pct / price, 4) if price > 0 else 0
                    if shares > 0:
                        dominant = next(
                            (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                            bundle.verdicts[0],
                        )
                        self.client.table("rht_backtest_trades").insert({
                            "run_id": run_id,
                            "ticker": ticker,
                            "date": today.isoformat(),
                            "action": action,
                            "shares": shares,
                            "price": price,
                            "signal_scores": {
                                "dominant_action": bundle.dominant_action,
                                "dominant_strategy": bundle.dominant_strategy,
                                "watchlist_score": bundle.watchlist_score,
                                "buy_count": bundle.buy_count,
                                "sell_count": bundle.sell_count,
                                "sharpe": sharpe,
                                "beta": beta,
                            },
                            "risk_label": label,
                            "status": "blocked",
                            "rationale": dominant.rationale,
                        }).execute()

        # Force-close any remaining open positions at the last available price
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

            hold_days = (sell_date - pos["open_date"]).days
            tax_treatment = "long_term" if hold_days >= 365 else "short_term"

            # Update the specific trade record by its insert-time ID to avoid
            # clobbering multiple BUY rows for the same ticker on the same date.
            if pos.get("trade_id"):
                self.client.table("rht_backtest_trades").update({
                    "pnl": round(pnl, 2),
                    "hold_days": hold_days,
                    "tax_treatment": tax_treatment,
                }).eq("id", pos["trade_id"]).execute()

            del positions[ticker]

        return balance, pnl_list

    def _decide_action(self, bundle: MultiStrategyBundle, config: dict) -> str | None:
        if (
            bundle.dominant_action == "BUY"
            and bundle.buy_count >= 1
            and bundle.avg_buy_conviction >= config["min_buy_conviction"]
        ):
            return "BUY"
        if bundle.dominant_action == "SELL" and bundle.sell_count >= config["min_sell_strategies"]:
            return "SELL"
        return None

    def _extract_sharpe(self, bundle: MultiStrategyBundle) -> float | None:
        """Return Sharpe from the statistics verdict. None means statistics didn't run → skip."""
        for v in bundle.verdicts:
            if v.strategy == "statistics" and "sharpe" in v.signals:
                return float(v.signals["sharpe"])
        return None

    def _extract_beta(self, bundle: MultiStrategyBundle) -> float:
        for v in bundle.verdicts:
            if v.strategy == "statistics" and "beta" in v.signals:
                return float(v.signals["beta"])
        return 1.0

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
        # Serve from in-memory cache when available (warm_cache() must have been called)
        if ticker in self._ohlcv_cache:
            lookback_start = as_of - timedelta(days=lookback_days + 30)
            cache = self._ohlcv_cache[ticker]
            rows = [
                cache[d] for d in sorted(cache)
                if lookback_start.isoformat() <= d <= as_of.isoformat()
            ][-lookback_days:]
        else:
            lookback_start = as_of - timedelta(days=lookback_days + 30)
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

        # Try per-date sentiment — in-memory cache first, then DB
        sentiment_score: float | None = None
        if ticker in self._sentiment_cache:
            sentiment_score = self._sentiment_cache[ticker].get(latest["date"])
        else:
            try:
                sent_row = (
                    self.client.table("rht_sentiment_cache")
                    .select("score")
                    .eq("ticker", ticker)
                    .eq("date", latest["date"])
                    .limit(1)
                    .execute()
                )
                if sent_row.data:
                    sentiment_score = float(sent_row.data[0]["score"])
            except Exception:
                pass

        if sentiment_score is None and news:
            scores = [n.get("sentiment_score", 0.5) for n in news]
            sentiment_score = sum(scores) / len(scores) if scores else 0.5

        sentiment = {"reddit_score": sentiment_score or 0.5, "x_score": sentiment_score or 0.5} if sentiment_score is not None else None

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

    def _write_daily_snapshot(
        self,
        run_id: str,
        day: date,
        cash: float,
        portfolio_value: float,
        positions: dict,
        tickers: list[str],
    ):
        unrealised = portfolio_value - cash
        open_pos = len(positions)

        # Collect macro data (VIX, yield curve) from any available ticker
        vix = yield_curve = None
        macro_row = None
        for t in tickers:
            row = self._get_macro_row(t, day)
            if row:
                macro_row = row
                break
        if macro_row:
            macro = macro_row if isinstance(macro_row, dict) else {}
            vix = macro.get("vix")
            yield_curve = macro.get("yield_curve")

        # Mean VADER sentiment across held tickers
        sentiment_avg = None
        if positions:
            scores = []
            for t in positions:
                try:
                    row = (
                        self.client.table("rht_sentiment_cache")
                        .select("score")
                        .eq("ticker", t)
                        .eq("date", day.isoformat())
                        .limit(1)
                        .execute()
                    )
                    if row.data:
                        scores.append(float(row.data[0]["score"]))
                except Exception:
                    pass
            if scores:
                sentiment_avg = round(sum(scores) / len(scores), 4)

        try:
            self.client.table("rht_run_daily_snapshots").upsert({
                "run_id": run_id,
                "date": day.isoformat(),
                "portfolio_value": round(portfolio_value, 2),
                "cash": round(cash, 2),
                "unrealised_pnl": round(unrealised, 2),
                "open_positions": open_pos,
                "sentiment_avg": sentiment_avg,
                "vix": vix,
                "yield_curve": yield_curve,
            }, on_conflict="run_id,date").execute()
        except Exception:
            pass

    def _get_macro_row(self, ticker: str, day: date) -> dict | None:
        try:
            result = (
                self.client.table("rht_historical_data")
                .select("macro")
                .eq("ticker", ticker)
                .eq("date", day.isoformat())
                .limit(1)
                .execute()
            )
            if result.data:
                macro = result.data[0].get("macro") or {}
                if isinstance(macro, str):
                    import json
                    macro = json.loads(macro)
                return macro
        except Exception:
            pass
        return None

    def _get_historical_row(self, ticker: str, day: date) -> dict | None:
        if ticker in self._ohlcv_cache:
            return self._ohlcv_cache[ticker].get(day.isoformat())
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
        update = {
            "final_balance": stats["final_balance"],
            "total_return_pct": stats["total_return_pct"],
            "win_rate_pct": stats["win_rate_pct"],
            "max_drawdown_pct": stats["max_drawdown_pct"],
            "total_trades": stats["total_trades"],
            "approved_trades": stats["approved_trades"],
            "blocked_trades": stats["blocked_trades"],
        }
        # Compute tax breakdown from trade records
        tax = self._compute_tax_breakdown(run_id)
        update["description"] = (
            f"ST gains: ${tax['short_term_gains']:.2f} (tax ~${tax['short_term_tax']:.2f}) | "
            f"LT gains: ${tax['long_term_gains']:.2f} (tax ~${tax['long_term_tax']:.2f}) | "
            f"Net after-tax: ${tax['after_tax_pnl']:.2f}"
        )
        self.client.table("rht_backtest_runs").update(update).eq("id", run_id).execute()

    def _compute_tax_breakdown(self, run_id: str) -> dict:
        """Compute short/long term realized gains and estimated taxes from closed trades."""
        result = self.client.table("rht_backtest_trades").select(
            "pnl,tax_treatment"
        ).eq("run_id", run_id).eq("status", "approved").not_.is_("pnl", "null").execute()
        st_gains = lt_gains = 0.0
        for row in (result.data or []):
            pnl = float(row.get("pnl") or 0)
            if pnl <= 0:
                continue  # losses offset but we don't model loss harvesting here
            if row.get("tax_treatment") == "long_term":
                lt_gains += pnl
            else:
                st_gains += pnl
        st_tax = st_gains * 0.42   # 37% federal + 5% state
        lt_tax = lt_gains * 0.25   # 20% federal + 5% state
        return {
            "short_term_gains": round(st_gains, 2),
            "long_term_gains": round(lt_gains, 2),
            "short_term_tax": round(st_tax, 2),
            "long_term_tax": round(lt_tax, 2),
            "after_tax_pnl": round(st_gains + lt_gains - st_tax - lt_tax, 2),
        }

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
