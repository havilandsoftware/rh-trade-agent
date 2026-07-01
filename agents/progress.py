from datetime import datetime, timezone
from .base import AgentBase


class Progress(AgentBase):
    def run(self, session_id: str) -> dict:
        session = self.get_session(session_id)
        trades = self._get_approved_trades(session_id)

        total_pnl, win_count, loss_count = self._compute_pnl(trades)
        # All mock trades use short-term rate (< 1 year holding by definition)
        short_term_pnl = max(0.0, total_pnl)
        long_term_pnl = 0.0
        tax_estimate = round(
            short_term_pnl * (
                self.config["tax_short_term_rate"] + self.config["tax_state_rate"]
            ),
            2,
        )
        after_tax_pnl = total_pnl - tax_estimate

        new_balance = float(session["starting_balance"]) + total_pnl
        blocked_count = self._count_blocked(session_id)

        self.client.table("rht_sessions").update({
            "current_balance": round(new_balance, 2),
        }).eq("id", session_id).execute()

        market_context = self._get_macro_context()

        # Goal progress toward target balance
        target = self.config["target_balance"]
        pct_to_goal = round(new_balance / target * 100, 2) if target > 0 else 0.0

        self.client.table("rht_progress_snapshots").insert({
            "session_id": session_id,
            "balance": round(new_balance, 2),
            "total_pnl": round(total_pnl, 2),
            "win_count": win_count,
            "loss_count": loss_count,
            "blocked_count": blocked_count,
            "market_context": market_context,
            "tax_estimate": tax_estimate,
            "short_term_pnl": round(short_term_pnl, 2),
            "long_term_pnl": round(long_term_pnl, 2),
        }).execute()

        self._check_milestones(session_id, trades, win_count, loss_count, new_balance, float(session["starting_balance"]))

        return {
            "balance": new_balance,
            "total_pnl": total_pnl,
            "after_tax_pnl": after_tax_pnl,
            "tax_estimate": tax_estimate,
            "short_term_pnl": short_term_pnl,
            "long_term_pnl": long_term_pnl,
            "win_count": win_count,
            "loss_count": loss_count,
            "blocked_count": blocked_count,
            "pct_to_goal": pct_to_goal,
            "target_balance": target,
        }

    def _get_approved_trades(self, session_id: str) -> list[dict]:
        result = (
            self.client.table("rht_mock_trades")
            .select("*")
            .eq("session_id", session_id)
            .eq("status", "approved")
            .eq("logically_deleted", False)
            .execute()
        )
        return result.data or []

    def _compute_pnl(self, trades: list[dict]) -> tuple[float, int, int]:
        """
        FIFO pairing: match each SELL against the earliest unmatched BUY for the same ticker.
        Open positions (BUY with no matching SELL) contribute zero realized P&L.
        Returns (total_pnl, win_count, loss_count).
        """
        from collections import deque

        buy_queues: dict[str, deque] = {}
        total_pnl = 0.0
        win_count = 0
        loss_count = 0

        # Sort by ts so we process chronologically
        sorted_trades = sorted(trades, key=lambda t: t.get("ts") or "")

        for trade in sorted_trades:
            ticker = trade["ticker"]
            shares = float(trade.get("shares") or 0)
            price = float(trade.get("price") or 0)

            if trade["action"] == "BUY":
                buy_queues.setdefault(ticker, deque()).append({"shares": shares, "price": price})
            elif trade["action"] == "SELL":
                queue = buy_queues.get(ticker, deque())
                remaining_sell = shares
                sell_pnl = 0.0
                while remaining_sell > 0 and queue:
                    buy = queue[0]
                    matched = min(buy["shares"], remaining_sell)
                    sell_pnl += (price - buy["price"]) * matched
                    buy["shares"] -= matched
                    remaining_sell -= matched
                    if buy["shares"] <= 0:
                        queue.popleft()
                total_pnl += sell_pnl
                if sell_pnl >= 0:
                    win_count += 1
                else:
                    loss_count += 1

        return total_pnl, win_count, loss_count

    def _count_blocked(self, session_id: str) -> int:
        result = (
            self.client.table("rht_mock_trades")
            .select("id", count="exact")
            .eq("session_id", session_id)
            .eq("status", "blocked")
            .execute()
        )
        return result.count or 0

    def _get_macro_context(self) -> dict:
        result = (
            self.client.table("rht_market_snapshots")
            .select("macro")
            .eq("ticker", "SPY")
            .order("ts", desc=True)
            .limit(1)
            .execute()
        )
        if result.data and result.data[0].get("macro"):
            return result.data[0]["macro"]
        return {}

    def _check_milestones(self, session_id: str, trades: list, wins: int, losses: int, balance: float, starting: float):
        total = wins + losses
        milestones = []
        if total == 10:
            milestones.append(f"First 10 completed trades. Win rate: {wins/total:.0%}.")
        if balance > starting * 1.1:
            milestones.append(f"Session up 10%+. Balance: ${balance:,.2f}.")
        drawdown = (starting - balance) / starting
        if drawdown > 0.15:
            milestones.append(f"WARNING: Session drawdown at {drawdown:.0%}. Consider reviewing risk settings.")

        for note in milestones:
            self.append_learning("progress", session_id, ["milestone"], note)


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
        agent = Progress()
        result = agent.run(session["id"])
        print(f"Progress: balance=${result['balance']:,.2f}, P&L=${result['total_pnl']:+,.2f}")
