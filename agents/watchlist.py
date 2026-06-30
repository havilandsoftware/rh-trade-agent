from datetime import datetime, timezone
from .base import AgentBase
from rh_math.signals import compute
from rh_math.models import MarketSnapshot


class Watchlist(AgentBase):
    REMOVE_BELOW_SCORE = 0.3
    REMOVE_AFTER_BLOCKS = 5
    CONSECUTIVE_LOW_CYCLES = 3

    def run(self, session_id: str) -> dict:
        active = self._get_active(session_id)
        added = 0
        removed = 0

        for entry in active:
            ticker = entry["ticker"]
            snapshots = self._get_snapshots(ticker)
            if not snapshots:
                continue

            bundle = compute(ticker, snapshots)
            score = (bundle.momentum_score + bundle.sentiment_score) / 2

            self.client.table("rht_watchlist").update({
                "signal_score": round(score, 4),
            }).eq("id", entry["id"]).execute()

            block_count = self._count_recent_blocks(session_id, ticker)
            if score < self.REMOVE_BELOW_SCORE or block_count >= self.REMOVE_AFTER_BLOCKS:
                reason = (
                    f"Signal score {score:.2f} below threshold {self.REMOVE_BELOW_SCORE}"
                    if score < self.REMOVE_BELOW_SCORE
                    else f"Arbitrator blocked {block_count} trades this session"
                )
                self.client.table("rht_watchlist").update({
                    "removed_at": datetime.now(timezone.utc).isoformat(),
                    "remove_reason": reason,
                }).eq("id", entry["id"]).execute()

                self.append_learning(
                    "watchlist", session_id,
                    ["removal", ticker.lower()],
                    f"Removed {ticker} from watchlist: {reason}."
                )
                removed += 1

        return {"added": added, "removed": removed}

    def _get_active(self, session_id: str) -> list[dict]:
        result = (
            self.client.table("rht_watchlist")
            .select("*")
            .eq("session_id", session_id)
            .is_("removed_at", "null")
            .execute()
        )
        return result.data or []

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

    def _count_recent_blocks(self, session_id: str, ticker: str) -> int:
        result = (
            self.client.table("rht_mock_trades")
            .select("id", count="exact")
            .eq("session_id", session_id)
            .eq("ticker", ticker)
            .eq("status", "blocked")
            .execute()
        )
        return result.count or 0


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
        agent = Watchlist()
        result = agent.run(session["id"])
        print(f"Watchlist: {result}")
