import os
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client
from rh_math.models import MarketSnapshot

load_dotenv()

LEARNINGS_PATH = Path("memory/learnings.md")
INSTRUCTIONS_PATH = Path("memory/instructions.md")
MAX_LEARNINGS_ENTRIES = 50


class AgentBase:
    def __init__(self):
        self.client = create_client(
            os.environ["SUPABASE_URL"],
            os.environ["SUPABASE_SERVICE_KEY"],
        )
        self.config = {
            # Risk gates
            "risk_max_drawdown_pct": float(os.getenv("RISK_MAX_DRAWDOWN_PCT", 20)),
            "risk_max_per_trade_pct": float(os.getenv("RISK_MAX_PER_TRADE_PCT", 5)),
            "risk_vol_ceiling": float(os.getenv("RISK_VOL_CEILING", 0.85)),
            "risk_min_sharpe": float(os.getenv("RISK_MIN_SHARPE", 0.5)),
            "risk_min_label": os.getenv("RISK_MIN_LABEL_TO_APPROVE", "HIGH"),
            # Sentiment
            "sentiment_refresh_hours": int(os.getenv("SENTIMENT_REFRESH_HOURS", 2)),
            # Trading frequency / compliance
            "avoid_day_trading": os.getenv("AVOID_DAY_TRADING", "true").lower() == "true",
            "max_trades_per_week": int(os.getenv("MAX_TRADES_PER_WEEK", 10)),
            "min_hold_days": int(os.getenv("MIN_HOLD_DAYS", 1)),
            # Capital gains tax rates
            "tax_short_term_rate": float(os.getenv("TAX_SHORT_TERM_RATE", 0.37)),
            "tax_long_term_rate": float(os.getenv("TAX_LONG_TERM_RATE", 0.20)),
            "tax_state_rate": float(os.getenv("TAX_STATE_RATE", 0.05)),
            # $1M goal
            "target_balance": float(os.getenv("TARGET_BALANCE", 1_000_000)),
            "target_years": int(os.getenv("TARGET_YEARS", 5)),
        }
        self.learnings = self._load_learnings()
        self.instructions = self._load_instructions()

    # ------------------------------------------------------------------ #
    # Shared DB helpers — avoids duplication across agent classes
    # ------------------------------------------------------------------ #

    def get_session(self, session_id: str) -> dict:
        """Fetch session row. Raises RuntimeError if not found."""
        result = self.client.table("rht_sessions").select("*").eq("id", session_id).limit(1).execute()
        if not result.data:
            raise RuntimeError(f"No session found for id={session_id}")
        return result.data[0]

    def get_active_tickers(self, session_id: str) -> list[str]:
        """Return tickers currently on the watchlist (not removed)."""
        result = (
            self.client.table("rht_watchlist")
            .select("ticker")
            .eq("session_id", session_id)
            .is_("removed_at", "null")
            .execute()
        )
        return [row["ticker"] for row in (result.data or [])]

    def get_snapshots(self, ticker: str) -> list[MarketSnapshot]:
        """Return the most-recent snapshot for a ticker as a list."""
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
            ts=datetime.fromisoformat(row["ts"].replace("Z", "+00:00")),
            price=float(row["price"] or 0),
            volume=int(row["volume"] or 0),
            price_history=row.get("price_history") or [],
            sentiment=row.get("sentiment"),
            macro=row.get("macro"),
        )]

    # ------------------------------------------------------------------ #
    # Learning / memory helpers
    # ------------------------------------------------------------------ #

    def _load_learnings(self) -> str:
        if not LEARNINGS_PATH.exists():
            return ""
        lines = LEARNINGS_PATH.read_text().splitlines()
        sections = "\n".join(lines).split("\n## ")
        recent = sections[-MAX_LEARNINGS_ENTRIES:]
        return "\n## ".join(recent)

    def _load_instructions(self) -> str:
        if not INSTRUCTIONS_PATH.exists():
            return ""
        return INSTRUCTIONS_PATH.read_text()

    def append_learning(self, agent_name: str, session_id: str, tags: list[str], content: str):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        tags_str = ", ".join(tags)
        entry = f"\n## {now} | {agent_name} | session:{session_id}\n**tags:** [{tags_str}]\n{content}\n"
        with open(LEARNINGS_PATH, "a") as f:
            f.write(entry)
        self.client.table("rht_agent_memory").insert({
            "agent_name": agent_name,
            "memory_type": "learning",
            "content": content,
            "session_id": session_id,
            "tags": tags,
        }).execute()
