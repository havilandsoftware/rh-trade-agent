from datetime import datetime, timezone


def get_active_session(client) -> dict | None:
    result = (
        client.table("rht_sessions")
        .select("*")
        .eq("status", "active")
        .limit(1)
        .execute()
    )
    return result.data[0] if result.data else None


def create_session(client, starting_balance: float = 5000.0) -> dict:
    result = (
        client.table("rht_sessions")
        .insert({
            "starting_balance": starting_balance,
            "current_balance": starting_balance,
            "status": "active",
        })
        .execute()
    )
    return result.data[0]


def reset(client, new_balance: float = 5000.0, clear_watchlist: bool = False) -> dict:
    active = get_active_session(client)
    if active:
        old_id = active["id"]
        # Mark old session as reset
        client.table("rht_sessions").update({
            "status": "reset",
            "reset_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", old_id).execute()

        # Logically delete old mock_trades
        client.table("rht_mock_trades").update({
            "logically_deleted": True,
        }).eq("session_id", old_id).execute()

        # Optionally clear watchlist
        if clear_watchlist:
            client.table("rht_watchlist").update({
                "removed_at": datetime.now(timezone.utc).isoformat(),
                "remove_reason": "session reset",
            }).eq("session_id", old_id).is_("removed_at", "null").execute()

    new_session = create_session(client, starting_balance=new_balance)
    _append_reset_marker(active["id"] if active else None, new_session["id"], new_balance)
    return new_session


def _append_reset_marker(old_session_id: str | None, new_session_id: str, balance: float):
    try:
        with open("memory/learnings.md", "a") as f:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
            f.write(f"\n## {now} | system | session:{new_session_id}\n")
            f.write(f"**tags:** [reset]\n")
            f.write(f"Session reset. Previous session: {old_session_id}. New balance: ${balance:,.2f}.\n")
    except OSError:
        pass  # non-fatal if memory dir not present
