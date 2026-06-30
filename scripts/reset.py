"""Session reset script.

Usage:
    uv run python -m scripts.reset [--balance 5000] [--clear-watchlist]
    uv run reset [--balance 5000] [--clear-watchlist]
"""
from __future__ import annotations

import argparse
import os
from dotenv import load_dotenv
from supabase import create_client
from session.manager import reset

load_dotenv()


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset the active trading session")
    parser.add_argument("--balance", type=float, default=5000.0, help="Starting balance for new session")
    parser.add_argument("--clear-watchlist", action="store_true", help="Also clear the watchlist on reset")
    args = parser.parse_args()

    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    new_session = reset(client, new_balance=args.balance, clear_watchlist=args.clear_watchlist)
    print(f"Session reset. New session ID: {new_session['id']} | Balance: ${args.balance:,.2f}")


if __name__ == "__main__":
    main()
