from datetime import datetime, timezone
from .base import AgentBase
from rh_math.signals import compute
from rh_math.statistics import compute_statistics
from rh_math.models import MarketSnapshot
from dataclasses import asdict


class Monitor(AgentBase):
    MIN_MOMENTUM_TO_BUY = 0.55  # ~0.3σ positive momentum — meaningful directional signal
    MAX_MOMENTUM_TO_SELL = 0.35

    def run(self, session_id: str) -> int:
        session = self._get_session(session_id)
        active_tickers = self._get_active_tickers(session_id)
        all_snapshots = {t: self._get_snapshots(t) for t in active_tickers}

        written = 0
        for ticker in active_tickers:
            snapshots = all_snapshots.get(ticker, [])
            if not snapshots:
                continue

            bundle = compute(ticker, snapshots, all_snapshots)
            if bundle.data_quality == "insufficient":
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
            except Exception:
                sharpe = 0.5

            self.client.table("rht_mock_trades").insert({
                "session_id": session_id,
                "ticker": ticker,
                "action": action,
                "shares": shares,
                "price": price,
                "rationale": bundle.explanation,
                "signal_scores": {
                    "momentum_score": bundle.momentum_score,
                    "volatility_score": bundle.volatility_score,
                    "sentiment_score": bundle.sentiment_score,
                    "z_score": bundle.z_score,
                    "beta": bundle.beta,
                    "dominant_signal": bundle.dominant_signal,
                    "sharpe": sharpe,
                },
                "status": "pending_review",
                "logically_deleted": False,
            }).execute()
            written += 1

        return written

    def _decide_action(self, bundle) -> str | None:
        if bundle.momentum_score >= self.MIN_MOMENTUM_TO_BUY and bundle.sentiment_score >= 0.5:
            return "BUY"
        if bundle.momentum_score <= self.MAX_MOMENTUM_TO_SELL:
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
