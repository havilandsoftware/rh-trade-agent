import os
from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client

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
            "risk_max_drawdown_pct": float(os.getenv("RISK_MAX_DRAWDOWN_PCT", 20)),
            "risk_max_per_trade_pct": float(os.getenv("RISK_MAX_PER_TRADE_PCT", 5)),
            "risk_vol_ceiling": float(os.getenv("RISK_VOL_CEILING", 0.85)),
            "risk_min_sharpe": float(os.getenv("RISK_MIN_SHARPE", 0.5)),
            "risk_min_label": os.getenv("RISK_MIN_LABEL_TO_APPROVE", "HIGH"),
            "sentiment_refresh_hours": int(os.getenv("SENTIMENT_REFRESH_HOURS", 2)),
            # Trading frequency / compliance
            "avoid_day_trading": os.getenv("AVOID_DAY_TRADING", "true").lower() == "true",
            "max_trades_per_week": int(os.getenv("MAX_TRADES_PER_WEEK", 10)),
            "min_hold_days": int(os.getenv("MIN_HOLD_DAYS", 1)),
            # Capital gains tax rates
            "tax_short_term_rate": float(os.getenv("TAX_SHORT_TERM_RATE", 0.37)),
            "tax_long_term_rate": float(os.getenv("TAX_LONG_TERM_RATE", 0.20)),
            "tax_state_rate": float(os.getenv("TAX_STATE_RATE", 0.05)),
            # $1M goal configuration
            "target_balance": float(os.getenv("TARGET_BALANCE", 1_000_000)),
            "target_years": int(os.getenv("TARGET_YEARS", 5)),
        }
        self.learnings = self._load_learnings()
        self.instructions = self._load_instructions()

    def _load_learnings(self) -> str:
        if not LEARNINGS_PATH.exists():
            return ""
        lines = LEARNINGS_PATH.read_text().splitlines()
        # Return only last MAX_LEARNINGS_ENTRIES sections
        sections = "\n".join(lines).split("\n## ")
        recent = sections[-MAX_LEARNINGS_ENTRIES:]
        return "\n## ".join(recent)

    def _load_instructions(self) -> str:
        if not INSTRUCTIONS_PATH.exists():
            return ""
        return INSTRUCTIONS_PATH.read_text()

    def append_learning(self, agent_name: str, session_id: str, tags: list[str], content: str):
        from datetime import datetime, timezone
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
