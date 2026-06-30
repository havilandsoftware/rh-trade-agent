import pytest
from unittest.mock import MagicMock, call
from session.manager import get_active_session, create_session, reset


def _mock_client_with_session(session_data: dict | None):
    client = MagicMock()
    execute_mock = MagicMock()
    execute_mock.data = [session_data] if session_data else []
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value = execute_mock
    return client


def test_get_active_session_returns_session_when_exists():
    session = {"id": "abc-123", "status": "active", "current_balance": 5000.0}
    client = _mock_client_with_session(session)
    result = get_active_session(client)
    assert result == session


def test_get_active_session_returns_none_when_no_session():
    client = _mock_client_with_session(None)
    result = get_active_session(client)
    assert result is None


def test_create_session_inserts_row():
    client = MagicMock()
    new_session = {"id": "new-uuid", "starting_balance": 7500.0, "current_balance": 7500.0, "status": "active"}
    client.table.return_value.insert.return_value.execute.return_value.data = [new_session]
    result = create_session(client, starting_balance=7500.0)
    assert result["id"] == "new-uuid"
    assert result["starting_balance"] == 7500.0


def test_reset_marks_old_session_and_creates_new():
    client = MagicMock()
    # active session query
    active_session = {"id": "old-uuid", "status": "active", "current_balance": 4800.0}
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [active_session]
    # new session insert
    new_session = {"id": "new-uuid", "starting_balance": 5000.0, "current_balance": 5000.0, "status": "active"}
    client.table.return_value.insert.return_value.execute.return_value.data = [new_session]

    result = reset(client, new_balance=5000.0, clear_watchlist=False)
    assert result["id"] == "new-uuid"


def test_reset_logically_deletes_old_mock_trades():
    client = MagicMock()
    active_session = {"id": "old-uuid", "status": "active", "current_balance": 4800.0}
    client.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [active_session]
    client.table.return_value.insert.return_value.execute.return_value.data = [{"id": "new-uuid", "starting_balance": 5000.0, "current_balance": 5000.0, "status": "active"}]

    reset(client, new_balance=5000.0)

    # verify update was called on mock_trades (rht_mock_trades contains "mock_trades")
    update_calls = [str(c) for c in client.table.call_args_list]
    assert any("mock_trades" in c for c in update_calls)
