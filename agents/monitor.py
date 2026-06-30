from datetime import datetime, timezone, timedelta
from .base import AgentBase
from rh_math.strategies import evaluate, MultiStrategyBundle
from rh_math.statistics import compute_statistics


class Monitor(AgentBase):
    # BUY: dominant action is BUY, at least 1 strategy agrees, conviction meaningful
    MIN_BUY_CONVICTION = 0.3
    # SELL: dominant action is SELL, at least 1 strategy agrees
    MIN_SELL_STRATEGIES = 1

    def run(self, session_id: str) -> int:
        session = self.get_session(session_id)
        active_tickers = self.get_active_tickers(session_id)
        all_snapshots = {t: self.get_snapshots(t) for t in active_tickers}

        written = 0
        for ticker in active_tickers:
            snapshots = all_snapshots.get(ticker, [])
            if not snapshots:
                continue

            bundle = evaluate(ticker, snapshots, all_snapshots)
            if not bundle.verdicts:
                continue

            action = self._decide_action(bundle)
            if action is None:
                continue

            # Enforce min_hold_days: don't SELL if an open BUY is too recent
            if action == "SELL" and not self._hold_period_satisfied(session_id, ticker):
                continue

            price = snapshots[-1].price if snapshots else 0.0
            balance = float(session["current_balance"])
            max_trade_value = balance * (self.config["risk_max_per_trade_pct"] / 100)
            shares = round(max_trade_value / price, 4) if price > 0 else 0

            if shares <= 0:
                continue

            # Extract Sharpe from the statistics verdict if available; block if below threshold
            sharpe = self._extract_sharpe(bundle, snapshots)
            if sharpe is None:
                # Can't compute Sharpe — treat as insufficient data, skip
                continue
            beta = self._extract_beta(bundle)

            # Dominant strategy drives the rationale; all strategy verdicts recorded
            dominant = next(
                (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                bundle.verdicts[0],
            )

            self.client.table("rht_mock_trades").insert({
                "session_id": session_id,
                "ticker": ticker,
                "action": action,
                "shares": shares,
                "price": price,
                "rationale": (
                    f"[{bundle.dominant_strategy.upper()}] {dominant.rationale} "
                    f"({bundle.buy_count}B/{bundle.sell_count}S/{bundle.hold_count}H strategies agree)"
                ),
                "signal_scores": {
                    "dominant_action": bundle.dominant_action,
                    "dominant_strategy": bundle.dominant_strategy,
                    "watchlist_score": bundle.watchlist_score,
                    "buy_count": bundle.buy_count,
                    "sell_count": bundle.sell_count,
                    "strategies": [
                        {"strategy": v.strategy, "action": v.action, "conviction": v.conviction}
                        for v in bundle.verdicts
                    ],
                    "sharpe": sharpe,
                    "beta": beta,
                },
                "status": "pending_review",
                "logically_deleted": False,
            }).execute()
            written += 1

        return written

    def _decide_action(self, bundle: MultiStrategyBundle) -> str | None:
        if (
            bundle.dominant_action == "BUY"
            and bundle.buy_count >= 1
            and bundle.avg_buy_conviction >= self.MIN_BUY_CONVICTION
        ):
            return "BUY"
        if bundle.dominant_action == "SELL" and bundle.sell_count >= self.MIN_SELL_STRATEGIES:
            return "SELL"
        return None

    def _hold_period_satisfied(self, session_id: str, ticker: str) -> bool:
        """Return True if the oldest open BUY for ticker has been held ≥ min_hold_days."""
        min_days = self.config["min_hold_days"]
        if min_days <= 0:
            return True
        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=min_days)).isoformat()
        result = (
            self.client.table("rht_mock_trades")
            .select("ts")
            .eq("session_id", session_id)
            .eq("ticker", ticker)
            .eq("action", "BUY")
            .eq("status", "approved")
            .eq("logically_deleted", False)
            .lte("ts", cutoff)
            .limit(1)
            .execute()
        )
        return bool(result.data)

    def _extract_sharpe(self, bundle: MultiStrategyBundle, snapshots) -> float | None:
        """Return Sharpe from the statistics verdict signals, or compute directly. None = insufficient data."""
        for v in bundle.verdicts:
            if v.strategy == "statistics" and "sharpe" in v.signals:
                return float(v.signals["sharpe"])
        # Fallback: compute directly if statistics strategy didn't run
        try:
            stats = compute_statistics(snapshots)
            return stats.get("sharpe")
        except Exception:
            return None

    def _extract_beta(self, bundle: MultiStrategyBundle) -> float:
        for v in bundle.verdicts:
            if v.strategy == "statistics" and "beta" in v.signals:
                return float(v.signals["beta"])
        return 1.0


if __name__ == "__main__":
    import os
    from session.manager import get_active_session
    from supabase import create_client
    from dotenv import load_dotenv
    load_dotenv()
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    session = get_active_session(client)
    if not session:
        print("No active session.")
    else:
        agent = Monitor()
        count = agent.run(session["id"])
        print(f"Monitor wrote {count} pending_review trades")
