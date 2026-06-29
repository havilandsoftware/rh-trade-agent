"""Session reset script.

Usage:
    uv run python -m scripts.reset [--balance 5000] [--clear-watchlist]
    uv run reset [--balance 5000] [--clear-watchlist]
"""
from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset the trading session.")
    parser.add_argument(
        "--balance",
        type=float,
        default=5000.0,
        help="Starting balance for the new session (default: 5000.0)",
    )
    parser.add_argument(
        "--clear-watchlist",
        action="store_true",
        help="Also clear the watchlist when resetting.",
    )
    args = parser.parse_args()

    print(f"[reset] Starting new session with balance={args.balance}")
    if args.clear_watchlist:
        print("[reset] Clearing watchlist.")
    # TODO(Task 3+): implement Supabase session reset logic.


if __name__ == "__main__":
    main()
