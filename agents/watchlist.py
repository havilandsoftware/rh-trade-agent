from datetime import datetime, timezone
from .base import AgentBase
from rh_math.strategies import evaluate
from rh_math.models import MarketSnapshot


class Watchlist(AgentBase):
    # Remove if watchlist_score drops this low — multi-strategy consensus is bearish
    REMOVE_BELOW_SCORE = 0.25
    REMOVE_AFTER_BLOCKS = 5
    # Remove if 2+ strategies SELL and zero strategies BUY
    REMOVE_ON_SELL_AGREEMENT = True

    def run(self, session_id: str) -> dict:
        active = self._get_active(session_id)
        all_snapshots = {entry["ticker"]: self._get_snapshots(entry["ticker"]) for entry in active}
        added = 0
        removed = 0

        for entry in active:
            ticker = entry["ticker"]
            snapshots = all_snapshots.get(ticker, [])
            if not snapshots:
                continue

            bundle = evaluate(ticker, snapshots, all_snapshots)

            self.client.table("rht_watchlist").update({
                "signal_score": round(bundle.watchlist_score, 4),
            }).eq("id", entry["id"]).execute()

            # Write per-strategy breakdown as a learning for later analysis
            strategy_breakdown = [
                {"strategy": v.strategy, "action": v.action, "conviction": round(v.conviction, 4)}
                for v in bundle.verdicts
            ]
            self.append_learning(
                "watchlist", session_id,
                ["strategy_votes", ticker.lower()],
                f"{ticker} strategy breakdown: {strategy_breakdown}. "
                f"buy={bundle.buy_count} sell={bundle.sell_count} hold={bundle.hold_count} "
                f"watchlist_score={bundle.watchlist_score:.4f}.",
            )

            block_count = self._count_recent_blocks(session_id, ticker)

            # Multi-strategy removal: sell agreement (≥2 SELL, 0 BUY) OR low watchlist score
            sell_agreement = (
                self.REMOVE_ON_SELL_AGREEMENT
                and bundle.sell_count >= 2
                and bundle.buy_count == 0
            )
            low_score = bundle.watchlist_score < self.REMOVE_BELOW_SCORE
            too_many_blocks = block_count >= self.REMOVE_AFTER_BLOCKS

            if low_score or sell_agreement or too_many_blocks:
                if sell_agreement:
                    reason = (
                        f"Strategy consensus: {bundle.sell_count} strategies SELL, "
                        f"0 BUY. Dominant: {bundle.dominant_strategy}."
                    )
                elif low_score:
                    reason = (
                        f"Watchlist score {bundle.watchlist_score:.2f} below "
                        f"threshold {self.REMOVE_BELOW_SCORE} "
                        f"({bundle.buy_count}B/{bundle.sell_count}S/{bundle.hold_count}H strategies)."
                    )
                else:
                    reason = f"Arbitrator blocked {block_count} trades this session."

                self.client.table("rht_watchlist").update({
                    "removed_at": datetime.now(timezone.utc).isoformat(),
                    "remove_reason": reason,
                }).eq("id", entry["id"]).execute()

                self.append_learning(
                    "watchlist", session_id,
                    ["removal", ticker.lower()],
                    f"Removed {ticker} from watchlist: {reason}. "
                    f"Strategies: {[v.strategy + '=' + v.action for v in bundle.verdicts]}.",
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
