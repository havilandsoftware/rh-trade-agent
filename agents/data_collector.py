"""
DataCollector agent — collects macroeconomic and government data.

Responsibility: fetch and persist raw data that other agents consume as context.
Makes NO trading decisions. Writes only to rht_macro_data.

Data sources:
  Treasury yields  — yfinance proxy tickers (^IRX=2y, ^FVX=5y, ^TNX=10y, ^TYX=30y)
  National debt    — fiscaldata.treasury.gov/api/v1/accounting/od/debt_to_penny
  Congress trades  — housestockwatcher.com/api/all-transactions (public API, no key)
  VIX              — yfinance ^VIX
  Fed funds rate   — FRED via requests (no key needed for recent-rate endpoint)

Run cadence: once per pipeline cycle (every 15 min). Data is append-only.
Congress disclosures are typically filed within 45 days of trade — treat as
lagging indicator. Yields and VIX update intraday.
"""
import os
import json
import requests
import yfinance as yf
from datetime import datetime, timezone, date, timedelta
from .base import AgentBase


# yfinance tickers for treasury yields
_YIELD_TICKERS = {
    "treasury_2y":  "^IRX",   # 13-week T-bill (proxy for short end)
    "treasury_10y": "^TNX",   # 10-year note
    "treasury_30y": "^TYX",   # 30-year bond
}


class DataCollector(AgentBase):
    """Collects macro and government data, writes to rht_macro_data."""

    def run(self) -> dict:
        yields = self._fetch_yields()
        debt = self._fetch_national_debt()
        vix = self._fetch_vix()
        fed_rate = self._fetch_fed_funds_rate()
        congress = self._fetch_congress_trades()

        spread = None
        t10 = yields.get("treasury_10y")
        t2 = yields.get("treasury_2y")
        if t10 is not None and t2 is not None:
            spread = round(t10 - t2, 4)

        row = {
            "treasury_2y":        yields.get("treasury_2y"),
            "treasury_10y":       yields.get("treasury_10y"),
            "treasury_30y":       yields.get("treasury_30y"),
            "yield_spread":       spread,
            "national_debt_usd":  debt.get("amount"),
            "debt_to_gdp_pct":    debt.get("debt_to_gdp_pct"),
            "vix":                vix,
            "fed_funds_rate":     fed_rate,
            "congress_trades":    json.dumps(congress),
            "sources": json.dumps({
                "treasury_yields": "yfinance (^IRX, ^TNX, ^TYX)",
                "national_debt":   "fiscaldata.treasury.gov",
                "congress_trades": "housestockwatcher.com",
                "vix":             "yfinance (^VIX)",
                "fed_funds_rate":  "FRED (federalreserve.gov)",
            }),
        }

        result = self.client.table("rht_macro_data").insert(row).execute()
        row_id = result.data[0]["id"] if result.data else None

        summary = {
            "id": row_id,
            "treasury_2y":   yields.get("treasury_2y"),
            "treasury_10y":  yields.get("treasury_10y"),
            "yield_spread":  spread,
            "national_debt": debt.get("amount"),
            "vix":           vix,
            "fed_rate":      fed_rate,
            "congress_trades_count": len(congress),
        }
        return summary

    # ------------------------------------------------------------------ #
    # Yield data
    # ------------------------------------------------------------------ #

    def _fetch_yields(self) -> dict:
        result = {}
        for key, ticker in _YIELD_TICKERS.items():
            try:
                t = yf.Ticker(ticker)
                hist = t.history(period="5d")
                if not hist.empty:
                    # Yields are quoted as annualised % — divide by 100 for decimal
                    result[key] = round(float(hist["Close"].iloc[-1]) / 100, 6)
            except Exception as exc:
                print(f"[data_collector] yield {ticker}: {exc}")
        return result

    # ------------------------------------------------------------------ #
    # National debt
    # ------------------------------------------------------------------ #

    def _fetch_national_debt(self) -> dict:
        """
        Fetches total public debt outstanding from fiscaldata.treasury.gov.
        Returns {"amount": float, "debt_to_gdp_pct": float | None}.
        GDP approximation: latest nominal U.S. GDP ~$28T (2024); updated annually.
        """
        try:
            url = (
                "https://api.fiscaldata.treasury.gov/services/api/v1/"
                "accounting/od/debt_to_penny"
                "?fields=record_date,tot_pub_debt_out_amt"
                "&sort=-record_date&limit=1"
            )
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            amount_str = data["data"][0]["tot_pub_debt_out_amt"]
            amount = float(amount_str)
            # Approximate GDP: ~$28.2T (2024 estimate, updated here manually each year)
            approx_gdp = 28_200_000_000_000
            debt_to_gdp = round(amount / approx_gdp * 100, 2) if approx_gdp else None
            return {"amount": amount, "debt_to_gdp_pct": debt_to_gdp}
        except Exception as exc:
            print(f"[data_collector] national debt: {exc}")
            return {}

    # ------------------------------------------------------------------ #
    # VIX
    # ------------------------------------------------------------------ #

    def _fetch_vix(self) -> float | None:
        try:
            t = yf.Ticker("^VIX")
            hist = t.history(period="5d")
            if not hist.empty:
                return round(float(hist["Close"].iloc[-1]), 2)
        except Exception as exc:
            print(f"[data_collector] VIX: {exc}")
        return None

    # ------------------------------------------------------------------ #
    # Federal funds rate
    # ------------------------------------------------------------------ #

    def _fetch_fed_funds_rate(self) -> float | None:
        """
        Fetches the current federal funds target rate from the Federal Reserve
        data release (no API key required).
        Falls back to yfinance FEDFUNDS proxy if the primary source fails.
        """
        try:
            # FRED H.15 release — selected interest rates
            url = "https://www.federalreserve.gov/releases/h15/current/h15.xml"
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(resp.content)
                ns = {"frb": "http://www.federalreserve.gov/Structure/CompactData/H_15/"}
                for series in root.findall(".//frb:Series", ns):
                    if series.get("INSTRUMENT") == "RIFSPFF_N.WW":
                        obs = series.findall("frb:Obs", ns)
                        if obs:
                            val = obs[-1].get("OBS_VALUE", "")
                            if val and val != "ND":
                                return round(float(val) / 100, 6)
        except Exception:
            pass

        # Fallback: FRED FEDFUNDS via yfinance (monthly data)
        try:
            t = yf.Ticker("^FED")
            hist = t.history(period="30d")
            if not hist.empty:
                return round(float(hist["Close"].iloc[-1]) / 100, 6)
        except Exception as exc:
            print(f"[data_collector] fed funds: {exc}")
        return None

    # ------------------------------------------------------------------ #
    # Congress stock disclosures
    # ------------------------------------------------------------------ #

    def _fetch_congress_trades(self, days_back: int = 30) -> list[dict]:
        """
        Fetches recent House member stock disclosures from housestockwatcher.com.
        Returns list of trades within the last `days_back` days.
        Each trade: {member, party, ticker, transaction_type, amount_range,
                     disclosed_date, traded_date, chamber}.
        """
        try:
            resp = requests.get(
                "https://housestockwatcher.com/api/all-transactions",
                timeout=15,
                headers={"User-Agent": "rh-trade-agent/1.0 (research)"},
            )
            if resp.status_code != 200:
                return self._fetch_senate_trades(days_back)

            cutoff = date.today() - timedelta(days=days_back)
            trades = []
            for row in resp.json():
                disclosed = row.get("disclosure_date") or row.get("transaction_date") or ""
                try:
                    disclosed_dt = date.fromisoformat(disclosed[:10])
                except Exception:
                    continue
                if disclosed_dt < cutoff:
                    continue
                ticker = (row.get("ticker") or "").strip().upper()
                if not ticker or ticker in ("", "N/A", "--"):
                    continue
                trades.append({
                    "member":           row.get("representative", ""),
                    "party":            row.get("party", ""),
                    "chamber":          "house",
                    "ticker":           ticker,
                    "transaction_type": row.get("type", ""),
                    "amount_range":     row.get("amount", ""),
                    "disclosed_date":   disclosed[:10],
                    "traded_date":      (row.get("transaction_date") or "")[:10],
                })
            return trades

        except Exception as exc:
            print(f"[data_collector] congress trades (house): {exc}")
            return self._fetch_senate_trades(days_back)

    def _fetch_senate_trades(self, days_back: int = 30) -> list[dict]:
        """Fallback: Senate stock disclosures from senatestockwatcher.com."""
        try:
            resp = requests.get(
                "https://senatestockwatcher.com/api/all-transactions",
                timeout=15,
                headers={"User-Agent": "rh-trade-agent/1.0 (research)"},
            )
            if resp.status_code != 200:
                return []

            cutoff = date.today() - timedelta(days=days_back)
            trades = []
            for row in resp.json():
                disclosed = (row.get("disclosure_date") or "")[:10]
                try:
                    if date.fromisoformat(disclosed) < cutoff:
                        continue
                except Exception:
                    continue
                ticker = (row.get("ticker") or "").strip().upper()
                if not ticker or ticker in ("", "N/A", "--"):
                    continue
                trades.append({
                    "member":           row.get("senator", ""),
                    "party":            row.get("party", ""),
                    "chamber":          "senate",
                    "ticker":           ticker,
                    "transaction_type": row.get("type", ""),
                    "amount_range":     row.get("amount", ""),
                    "disclosed_date":   disclosed,
                    "traded_date":      (row.get("transaction_date") or "")[:10],
                })
            return trades
        except Exception as exc:
            print(f"[data_collector] congress trades (senate): {exc}")
            return []


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    agent = DataCollector()
    result = agent.run()
    print("[data_collector] Collected:")
    for k, v in result.items():
        print(f"  {k}: {v}")
