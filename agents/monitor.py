from datetime import datetime, timezone
from .base import AgentBase
from rh_math.strategies import evaluate, MultiStrategyBundle
from rh_math.statistics import compute_statistics
from rh_math.models import MarketSnapshot


class Monitor(AgentBase):
    # BUY: dominant action is BUY, at least 1 strategy agrees, conviction meaningful
    MIN_BUY_CONVICTION = 0.3
    # SELL: dominant action is SELL, at least 1 strategy agrees
    MIN_SELL_STRATEGIES = 1

    def run(self, session_id: str) -> int:
        session = self._get_session(session_id)
        active_tickers = self._get_active_tickers(session_id)
        all_snapshots = {t: self._get_snapshots(t) for t in active_tickers}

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

            price = snapshots[-1].price if snapshots else 0.0
            balance = float(session["current_balance"])
            max_trade_value = balance * (self.config["risk_max_per_trade_pct"] / 100)
            shares = round(max_trade_value / price, 4) if price > 0 else 0

            if shares <= 0:
                continue

            try:
                stats = compute_statistics(snapshots)
                sharpe = stats.get("sharpe", 0.5)
                beta = stats.get("beta", 1.0)
            except Exception:
                sharpe = 0.5
                beta = 1.0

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

    def _get_session(self, session_id: str) -> dict:
        result = self.client.table("rht_sessions").select("*").eq("id", session_id).limit(1).execute()
        return result.data[0]

    def _get_active_tickers(self, session_id: str) -> list[str]:
        result = (
            self.client.table("rht_watchlist")
            .select("ticker")
            .eq("session_id", session_id)
            .is_("removed_at", "null")
            .execute()
        )
        return [row["ticker"] for row in (result.data or [])]

    def _get_snapshots(self, ticker: str) -> list[MarketSnapshot]:
        result = (
            self.client.table("rht_market_snapshots")
            .select("*")
            .eq("ticker", ticker)
            .order("ts", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return []
        row = result.data[0]
        return [MarketSnapshot(
            ticker=row["ticker"],
            ts=datetime.fromisoformat(row["ts"]),
            price=float(row["price"] or 0),
            volume=int(row["volume"] or 0),
            price_history=row.get("price_history") or [],
            sentiment=row.get("sentiment"),
            macro=row.get("macro"),
        )]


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
