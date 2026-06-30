"""
Tests for agents/data_collector.py.

All HTTP calls and yfinance are mocked — no network access required.
"""
import json
import pytest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch, PropertyMock


# ---------------------------------------------------------------------------
# Helpers to build a DataCollector with a mocked Supabase client
# ---------------------------------------------------------------------------

def _make_collector():
    """
    Instantiate DataCollector with all external I/O stubbed out.
    Patches: supabase.create_client, dotenv.load_dotenv.
    Returns (collector, mock_supabase_client).
    """
    with patch("agents.base.load_dotenv"), \
         patch("agents.base.create_client") as mock_create:

        mock_client = MagicMock()
        # insert().execute() returns a row with an id
        mock_client.table.return_value.insert.return_value.execute.return_value.data = [
            {"id": "test-uuid"}
        ]
        mock_create.return_value = mock_client

        import os
        os.environ.setdefault("SUPABASE_URL", "http://localhost:54321")
        os.environ.setdefault("SUPABASE_SERVICE_KEY", "test-key")

        from agents.data_collector import DataCollector
        collector = DataCollector()
        collector.client = mock_client  # ensure tests see the mock
    return collector, mock_client


def _make_hist_df(value: float):
    """Return a pandas-like DataFrame stub with a single Close value."""
    import pandas as pd
    return pd.DataFrame({"Close": [value]})


# ---------------------------------------------------------------------------
# test_run_inserts_row
# ---------------------------------------------------------------------------

def test_run_inserts_row():
    """Happy path: run() fetches all data and calls rht_macro_data.insert once."""
    collector, mock_client = _make_collector()

    def fake_ticker(symbol):
        t = MagicMock()
        t.history.return_value = _make_hist_df(4.5)
        return t

    fake_debt_resp = MagicMock()
    fake_debt_resp.status_code = 200
    fake_debt_resp.json.return_value = {
        "data": [{"record_date": "2026-01-01", "tot_pub_debt_out_amt": "34000000000000"}]
    }

    fake_congress_resp = MagicMock()
    today_str = date.today().isoformat()
    fake_congress_resp.status_code = 200
    fake_congress_resp.json.return_value = [
        {
            "representative": "Jane Doe",
            "party": "D",
            "ticker": "AAPL",
            "type": "purchase",
            "amount": "$1,001-$15,000",
            "disclosure_date": today_str,
            "transaction_date": today_str,
        }
    ]

    with patch("agents.data_collector.yf.Ticker", side_effect=fake_ticker), \
         patch("agents.data_collector.requests.get") as mock_get:

        def side_effect(url, **kwargs):
            if "federalreserve" in url or "h15" in url:
                r = MagicMock()
                r.status_code = 404
                return r
            if "housestockwatcher" in url:
                return fake_congress_resp
            return fake_debt_resp

        mock_get.side_effect = side_effect

        result = collector.run()

    # insert should have been called once for rht_macro_data
    mock_client.table.assert_any_call("rht_macro_data")
    insert_call = mock_client.table("rht_macro_data").insert
    assert insert_call.called, "rht_macro_data.insert was not called"
    assert result["id"] == "test-uuid"


# ---------------------------------------------------------------------------
# test_congress_trades_filtered_by_date
# ---------------------------------------------------------------------------

def test_congress_trades_filtered_by_date():
    """Trades disclosed more than 30 days ago must be excluded."""
    collector, _ = _make_collector()

    today = date.today()
    old_date = (today - timedelta(days=45)).isoformat()
    recent_date = (today - timedelta(days=5)).isoformat()

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = [
        {
            "representative": "Old Trade",
            "party": "R",
            "ticker": "MSFT",
            "type": "sale",
            "amount": "$1,001-$15,000",
            "disclosure_date": old_date,
            "transaction_date": old_date,
        },
        {
            "representative": "Recent Trade",
            "party": "D",
            "ticker": "GOOGL",
            "type": "purchase",
            "amount": "$15,001-$50,000",
            "disclosure_date": recent_date,
            "transaction_date": recent_date,
        },
    ]

    with patch("agents.data_collector.requests.get", return_value=fake_resp):
        trades = collector._fetch_congress_trades(days_back=30)

    assert len(trades) == 1, f"Expected 1 recent trade, got {len(trades)}"
    assert trades[0]["ticker"] == "GOOGL"
    assert all(t["ticker"] != "MSFT" for t in trades), "Old trade should be excluded"


# ---------------------------------------------------------------------------
# test_yield_spread_computed
# ---------------------------------------------------------------------------

def test_yield_spread_computed():
    """yield_spread should equal treasury_10y - treasury_2y."""
    collector, mock_client = _make_collector()

    # ^IRX (2y proxy) → 4.5% → 0.045, ^TNX (10y) → 4.8% → 0.048, ^TYX (30y) → 5.0% → 0.050
    yield_values = {
        "^IRX": 4.50,
        "^TNX": 4.80,
        "^TYX": 5.00,
        "^VIX": 18.5,
    }

    def fake_ticker(symbol):
        t = MagicMock()
        t.history.return_value = _make_hist_df(yield_values.get(symbol, 0.0))
        return t

    fake_debt_resp = MagicMock()
    fake_debt_resp.status_code = 200
    fake_debt_resp.json.return_value = {
        "data": [{"record_date": "2026-01-01", "tot_pub_debt_out_amt": "34000000000000"}]
    }

    today_str = date.today().isoformat()
    fake_congress_resp = MagicMock()
    fake_congress_resp.status_code = 200
    fake_congress_resp.json.return_value = [
        {
            "representative": "Test",
            "party": "D",
            "ticker": "TSLA",
            "type": "purchase",
            "amount": "$1,001-$15,000",
            "disclosure_date": today_str,
            "transaction_date": today_str,
        }
    ]

    with patch("agents.data_collector.yf.Ticker", side_effect=fake_ticker), \
         patch("agents.data_collector.requests.get") as mock_get:

        def side_effect(url, **kwargs):
            if "federalreserve" in url or "h15" in url:
                r = MagicMock()
                r.status_code = 404
                return r
            if "housestockwatcher" in url:
                return fake_congress_resp
            return fake_debt_resp

        mock_get.side_effect = side_effect

        result = collector.run()

    # Verify the yield_spread in the inserted row
    inserted_row = mock_client.table("rht_macro_data").insert.call_args[0][0]
    expected_spread = round(0.0480 - 0.0450, 4)
    assert abs(inserted_row["yield_spread"] - expected_spread) < 1e-5, (
        f"yield_spread mismatch: got {inserted_row['yield_spread']}, expected {expected_spread}"
    )
    assert abs(inserted_row["treasury_10y"] - 0.0480) < 1e-5
    assert abs(inserted_row["treasury_2y"] - 0.0450) < 1e-5


# ---------------------------------------------------------------------------
# test_missing_yields_returns_none
# ---------------------------------------------------------------------------

def test_missing_yields_returns_none():
    """When yfinance raises for all yield tickers, yield fields are None — no crash."""
    collector, mock_client = _make_collector()

    def fake_ticker_raises(symbol):
        t = MagicMock()
        if symbol in ("^IRX", "^TNX", "^TYX", "^VIX"):
            t.history.side_effect = RuntimeError("yfinance offline")
        else:
            import pandas as pd
            t.history.return_value = pd.DataFrame()  # empty
        return t

    fake_debt_resp = MagicMock()
    fake_debt_resp.status_code = 200
    fake_debt_resp.json.return_value = {
        "data": [{"record_date": "2026-01-01", "tot_pub_debt_out_amt": "34000000000000"}]
    }

    today_str = date.today().isoformat()
    fake_congress_resp = MagicMock()
    fake_congress_resp.status_code = 200
    fake_congress_resp.json.return_value = [
        {
            "representative": "Test",
            "party": "R",
            "ticker": "AMZN",
            "type": "sale",
            "amount": "$1,001-$15,000",
            "disclosure_date": today_str,
            "transaction_date": today_str,
        }
    ]

    with patch("agents.data_collector.yf.Ticker", side_effect=fake_ticker_raises), \
         patch("agents.data_collector.requests.get") as mock_get:

        def side_effect(url, **kwargs):
            if "federalreserve" in url or "h15" in url:
                r = MagicMock()
                r.status_code = 404
                return r
            if "housestockwatcher" in url:
                return fake_congress_resp
            return fake_debt_resp

        mock_get.side_effect = side_effect

        # Must not raise
        result = collector.run()

    # All yield fields should be None in the inserted row
    inserted_row = mock_client.table("rht_macro_data").insert.call_args[0][0]
    assert inserted_row["treasury_2y"] is None, "treasury_2y should be None when yfinance fails"
    assert inserted_row["treasury_10y"] is None, "treasury_10y should be None when yfinance fails"
    assert inserted_row["yield_spread"] is None, "yield_spread should be None when yields unavailable"
    assert inserted_row["vix"] is None, "vix should be None when yfinance fails"
    # run() should still return a result dict (no exception)
    assert "id" in result
