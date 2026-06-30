import os
import json
import subprocess
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import yfinance as yf
from .base import AgentBase


MACRO_TICKERS = ["SPY", "QQQ", "^VIX"]


class InfoGathering(AgentBase):
    def run(self, session_id: str) -> list[str]:
        active_tickers = self._get_active_tickers(session_id)
        if not active_tickers:
            print("[info_gathering] No active tickers on watchlist. Fetching macro only.")

        all_tickers = list(set(active_tickers + MACRO_TICKERS))
        written = []

        with ThreadPoolExecutor(max_workers=8) as executor:
            price_futures = {executor.submit(self._fetch_price, t): t for t in all_tickers}
            sentiment_futures = {
                executor.submit(self._fetch_sentiment, t): t
                for t in active_tickers
                if self._needs_sentiment_refresh(t)
            }

            price_data = {}
            for future in as_completed(price_futures):
                ticker = price_futures[future]
                try:
                    price_data[ticker] = future.result()
                except Exception as e:
                    print(f"[info_gathering] Price fetch failed for {ticker}: {e}")

            sentiment_data = {}
            for future in as_completed(sentiment_futures):
                ticker = sentiment_futures[future]
                try:
                    sentiment_data[ticker] = future.result()
                except Exception as e:
                    print(f"[info_gathering] Sentiment fetch failed for {ticker}: {e}")

        macro = self._extract_macro(price_data)

        for ticker in active_tickers:
            if ticker not in price_data:
                continue
            row = self._build_snapshot_row(ticker, price_data[ticker], sentiment_data.get(ticker), macro)
            result = self.client.table("rht_market_snapshots").insert(row).execute()
            if result.data:
                written.append(ticker)

        return written

    def _get_active_tickers(self, session_id: str) -> list[str]:
        result = (
            self.client.table("rht_watchlist")
            .select("ticker")
            .eq("session_id", session_id)
            .is_("removed_at", "null")
            .execute()
        )
        return [row["ticker"] for row in (result.data or [])]

    def _fetch_price(self, ticker: str) -> dict:
        t = yf.Ticker(ticker)
        hist = t.history(period="60d")
        if hist.empty:
            return {}
        price_history = [
            {"ts": str(idx.date()), "price": float(row["Close"]), "volume": int(row["Volume"])}
            for idx, row in hist.iterrows()
        ]
        latest = hist.iloc[-1]
        return {
            "price": float(latest["Close"]),
            "volume": int(latest["Volume"]),
            "price_history": price_history,
        }

    def _fetch_sentiment(self, ticker: str) -> dict:
        try:
            result = subprocess.run(
                ["claude", "-p", f"/last30days {ticker} --emit=json"],
                capture_output=True, text=True, timeout=120
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                return {
                    "reddit_score": data.get("reddit_score", 0.5),
                    "x_score": data.get("x_score", 0.5),
                    "summary": data.get("summary", ""),
                }
        except Exception:
            pass
        return {"reddit_score": 0.5, "x_score": 0.5, "summary": "sentiment unavailable"}

    def _needs_sentiment_refresh(self, ticker: str) -> bool:
        refresh_hours = self.config["sentiment_refresh_hours"]
        result = (
            self.client.table("rht_market_snapshots")
            .select("ts")
            .eq("ticker", ticker)
            .not_.is_("sentiment", "null")
            .order("ts", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return True
        last_ts = datetime.fromisoformat(result.data[0]["ts"])
        return datetime.now(timezone.utc) - last_ts > timedelta(hours=refresh_hours)

    def _extract_macro(self, price_data: dict) -> dict:
        spy = price_data.get("SPY", {})
        qqq = price_data.get("QQQ", {})
        vix = price_data.get("^VIX", {})

        def pct_change(hist: list[dict]) -> float:
            if len(hist) < 2:
                return 0.0
            return (hist[-1]["price"] - hist[-2]["price"]) / hist[-2]["price"]

        return {
            "spy_change": pct_change(spy.get("price_history", [])),
            "qqq_change": pct_change(qqq.get("price_history", [])),
            "vix": vix.get("price", 0.0),
        }

    def _build_snapshot_row(self, ticker: str, price_data: dict, sentiment: dict | None, macro: dict) -> dict:
        return {
            "ticker": ticker,
            "price": price_data.get("price"),
            "volume": price_data.get("volume"),
            "price_history": price_data.get("price_history", []),
            "sentiment": sentiment,
            "macro": macro,
        }


if __name__ == "__main__":
    import os
    from session.manager import get_active_session
    from supabase import create_client
    from dotenv import load_dotenv
    load_dotenv()
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    session = get_active_session(client)
    if not session:
        print("No active session. Run: uv run python -m scripts.reset")
    else:
        agent = InfoGathering()
        written = agent.run(session["id"])
        print(f"Info gathering wrote snapshots for: {written}")
