import os
from datetime import datetime, timezone, date, timedelta
from .base import AgentBase

LABEL_ORDER = ["LOW", "MEDIUM", "HIGH", "BLOCKED"]


def _compute_risk_label(
    beta: float,
    position_size_pct: float,
    vol_ceiling: float,
    sharpe: float,
    min_sharpe: float,
) -> str:
    vol_score = beta * position_size_pct

    # vol_ceiling is the fractional ceiling (e.g. 0.85 means 85% of the hard cap)
    # hard cap is 0.1 (10% of portfolio value at stake per unit beta)
    hard_cap = 0.1
    threshold_blocked = hard_cap * vol_ceiling  # 0.085
    threshold_high = hard_cap * 0.35           # 0.035
    threshold_medium = hard_cap * 0.18         # 0.018

    if vol_score > threshold_blocked:
        return "BLOCKED"
    if sharpe < min_sharpe:
        return "BLOCKED"
    if vol_score > threshold_high:
        return "HIGH"
    if vol_score > threshold_medium:
        return "MEDIUM"
    return "LOW"


def _check_drawdown_limit(starting_balance: float, current_balance: float, max_drawdown_pct: float) -> bool:
    if starting_balance <= 0:
        return False
    drawdown_pct = (starting_balance - current_balance) / starting_balance * 100
    return drawdown_pct > max_drawdown_pct


def _should_approve(risk_label: str, min_label: str) -> bool:
    if risk_label not in LABEL_ORDER or min_label not in LABEL_ORDER:
        return False
    return LABEL_ORDER.index(risk_label) <= LABEL_ORDER.index(min_label)


class Arbitrator(AgentBase):
    def run(self, session_id: str) -> dict:
        session = self._get_session(session_id)
        pending_trades = self._get_pending_trades(session_id)

        drawdown_blocked = _check_drawdown_limit(
            starting_balance=float(session["starting_balance"]),
            current_balance=float(session["current_balance"]),
            max_drawdown_pct=self.config["risk_max_drawdown_pct"],
        )

        approved_count = 0
        blocked_count = 0
        weekly_approved = self._count_approved_this_week(session_id)

        for trade in pending_trades:
            signal_scores = trade.get("signal_scores") or {}
            beta = float(signal_scores.get("beta", 0.5))
            position_size_pct = float(session["current_balance"]) * (self.config["risk_max_per_trade_pct"] / 100)
            position_size_pct_ratio = position_size_pct / float(session["current_balance"]) if float(session["current_balance"]) > 0 else 0
            sharpe = float(signal_scores.get("sharpe", 0.5))

            if drawdown_blocked:
                label = "BLOCKED"
                verdict = (
                    f"All trades halted: session drawdown exceeds {self.config['risk_max_drawdown_pct']}% limit. "
                    f"Current balance: ${session['current_balance']:,.2f} vs starting ${session['starting_balance']:,.2f}."
                )
            elif weekly_approved >= self.config["max_trades_per_week"]:
                label = "BLOCKED"
                verdict = (
                    f"Weekly trade limit reached: {weekly_approved}/{self.config['max_trades_per_week']} "
                    f"trades approved this calendar week."
                )
            elif self.config["avoid_day_trading"] and self._is_day_trade(session_id, trade):
                label = "BLOCKED"
                verdict = (
                    f"Day trading blocked: {trade['ticker']} already has an opposing trade today. "
                    f"Set AVOID_DAY_TRADING=false to allow same-day round trips."
                )
            else:
                label = _compute_risk_label(
                    beta=beta,
                    position_size_pct=position_size_pct_ratio,
                    vol_ceiling=self.config["risk_vol_ceiling"],
                    sharpe=sharpe,
                    min_sharpe=self.config["risk_min_sharpe"],
                )
                verdict = self._build_verdict(label, beta, sharpe, trade)

            approved = _should_approve(label, self.config["risk_min_label"]) and label != "BLOCKED"
            new_status = "approved" if approved else "blocked"
            if approved:
                weekly_approved += 1

            self.client.table("rht_mock_trades").update({
                "risk_label": label,
                "arbitrator_verdict": verdict,
                "status": new_status,
                "risk_score": min(beta * position_size_pct_ratio, 1.0),
            }).eq("id", trade["id"]).execute()

            if os.getenv("ROBINHOOD_ENABLED", "false").lower() == "true" and approved:
                print(f"[arbitrator] Would submit to Robinhood: {trade['action']} {trade['shares']} {trade['ticker']} @ ${trade['price']:.2f}")

            if not approved:
                blocked_count += 1
                self._write_postmortem(session_id, trade, label, verdict)
            else:
                approved_count += 1

        return {"approved": approved_count, "blocked": blocked_count}

    def _get_session(self, session_id: str) -> dict:
        result = self.client.table("rht_sessions").select("*").eq("id", session_id).limit(1).execute()
        return result.data[0]

    def _get_pending_trades(self, session_id: str) -> list[dict]:
        result = (
            self.client.table("rht_mock_trades")
            .select("*")
            .eq("session_id", session_id)
            .eq("status", "pending_review")
            .eq("logically_deleted", False)
            .execute()
        )
        return result.data or []

    def _count_approved_this_week(self, session_id: str) -> int:
        today = date.today()
        week_start = today - timedelta(days=today.weekday())  # Monday
        result = (
            self.client.table("rht_mock_trades")
            .select("id", count="exact")
            .eq("session_id", session_id)
            .eq("status", "approved")
            .eq("logically_deleted", False)
            .gte("ts", week_start.isoformat())
            .execute()
        )
        return result.count or 0

    def _is_day_trade(self, session_id: str, trade: dict) -> bool:
        """Returns True if approving this trade would create a same-day round trip."""
        ticker = trade["ticker"]
        action = trade["action"]
        today = date.today()
        result = (
            self.client.table("rht_mock_trades")
            .select("action")
            .eq("session_id", session_id)
            .eq("ticker", ticker)
            .eq("logically_deleted", False)
            .gte("ts", today.isoformat())
            .execute()
        )
        for existing in (result.data or []):
            existing_action = existing.get("action", "")
            if existing_action != action:
                return True
        return False

    def _build_verdict(self, label: str, beta: float, sharpe: float, trade: dict) -> str:
        ticker = trade["ticker"]
        action = trade["action"]
        price = trade["price"]
        if label == "BLOCKED":
            return f"BLOCKED: {ticker} {action} @ ${price:.2f}. Beta {beta:.2f} x position size exceeds vol ceiling or Sharpe {sharpe:.2f} below minimum."
        return f"{label}: {ticker} {action} @ ${price:.2f}. Beta {beta:.2f}, Sharpe {sharpe:.2f}. Within risk parameters."

    def _write_postmortem(self, session_id: str, trade: dict, label: str, verdict: str):
        self.client.table("rht_agent_memory").insert({
            "agent_name": "arbitrator",
            "memory_type": "block_postmortem",
            "content": f"Blocked {trade['action']} {trade['ticker']}: {verdict}",
            "session_id": None,  # cross-session — survives resets
            "ticker": trade["ticker"],
            "tags": ["blocked", label.lower()],
        }).execute()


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
        agent = Arbitrator()
        result = agent.run(session["id"])
        print(f"Arbitrator: approved={result['approved']}, blocked={result['blocked']}")
