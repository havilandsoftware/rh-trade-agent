"""
Tests for backtest.seeder — uses an in-memory Supabase mock to avoid hitting the DB.
"""
import pytest
from datetime import date
from unittest.mock import MagicMock, patch, call


def _make_client(existing_rows=None):
    """Build a Supabase client mock that returns no existing rows by default."""
    client = MagicMock()
    select_chain = MagicMock()
    select_chain.execute.return_value = MagicMock(data=existing_rows or [])
    client.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value = select_chain
    client.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"id": "abc"}])
    client.table.return_value.upsert.return_value.execute.return_value = MagicMock(data=[{"id": "abc"}])
    return client


class TestSeedHistorical:
    def test_calls_yfinance(self):
        from backtest.seeder import seed_historical
        import pandas as pd

        df = pd.DataFrame(
            {"Close": [100.0, 101.0], "Open": [99.0, 100.0], "High": [102.0, 103.0],
             "Low": [98.0, 99.0], "Volume": [1000000, 1100000]},
            index=pd.to_datetime(["2023-01-03", "2023-01-04"]),
        )
        client = _make_client()

        with patch("yfinance.download", return_value=df) as mock_dl:
            result = seed_historical(
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 4),
                client=client,
            )

        # yfinance.download called for macro series + AAPL
        assert mock_dl.called
        # Verify AAPL was one of the downloaded tickers
        call_tickers = [c.args[0] if c.args else c.kwargs.get("tickers") for c in mock_dl.call_args_list]
        assert "AAPL" in call_tickers
        assert "AAPL" in result

    def test_skips_existing_rows(self):
        from backtest.seeder import seed_historical
        import pandas as pd

        df = pd.DataFrame(
            {"Close": [100.0], "Open": [99.0], "High": [102.0], "Low": [98.0], "Volume": [1000000]},
            index=pd.to_datetime(["2023-01-03"]),
        )
        client = _make_client()
        # Simulate existing row
        client.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(data=[{"id": "existing"}])

        with patch("yfinance.download", return_value=df):
            result = seed_historical(
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 3),
                client=client,
                overwrite=False,
            )

        assert result["AAPL"] == 0  # skipped

    def test_overwrite_uses_upsert(self):
        from backtest.seeder import seed_historical
        import pandas as pd

        df = pd.DataFrame(
            {"Close": [100.0], "Open": [99.0], "High": [102.0], "Low": [98.0], "Volume": [1000000]},
            index=pd.to_datetime(["2023-01-03"]),
        )
        client = _make_client()

        with patch("yfinance.download", return_value=df):
            seed_historical(
                tickers=["AAPL"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 3),
                client=client,
                overwrite=True,
            )

        client.table.return_value.upsert.assert_called()

    def test_empty_dataframe_returns_zero(self):
        from backtest.seeder import seed_historical
        import pandas as pd

        df = pd.DataFrame()
        client = _make_client()

        with patch("yfinance.download", return_value=df):
            result = seed_historical(
                tickers=["FAKE"],
                start=date(2023, 1, 3),
                end=date(2023, 1, 3),
                client=client,
            )

        assert result["FAKE"] == 0
