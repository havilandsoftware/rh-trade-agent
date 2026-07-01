"""
Live backtest runner with Rich terminal UI.

Run from Claude Code:
  uv run python -m backtest.run
  uv run python -m backtest.run --tickers AAPL NVDA --start 2022-01-01 --end 2024-12-31
  uv run python -m backtest.run --seed   # seed data first, then run

Or use the slash command: /backtest

Shows a live updating terminal dashboard as the engine replays each trading day:
  - Equity curve (ASCII sparkline)
  - Current day / action / strategy signals
  - Trade log (last 10 trades, color-coded BUY/SELL/BLOCKED)
  - Summary stats (P&L, win rate, drawdown)
"""
import os
import sys
import argparse
from datetime import date, timedelta
from dotenv import load_dotenv
from supabase import create_client

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich import box

load_dotenv()
console = Console()


# ------------------------------------------------------------------ #
# Sparkline helpers
# ------------------------------------------------------------------ #

SPARK_CHARS = "▁▂▃▄▅▆▇█"

def _sparkline(values: list[float], width: int = 40) -> str:
    if len(values) < 2:
        return "─" * min(width, len(values) or 1)
    lo, hi = min(values), max(values)
    rng = hi - lo or 1
    sampled = values[-width:] if len(values) > width else values
    return "".join(SPARK_CHARS[min(7, int((v - lo) / rng * 7))] for v in sampled)


def _color_pct(pct: float) -> str:
    if pct > 0:
        return f"[green]+{pct:.2f}%[/green]"
    elif pct < 0:
        return f"[red]{pct:.2f}%[/red]"
    return f"[dim]{pct:.2f}%[/dim]"


# ------------------------------------------------------------------ #
# Live UI state
# ------------------------------------------------------------------ #

class BacktestState:
    def __init__(self, name: str, tickers: list[str], starting_balance: float):
        self.name = name
        self.tickers = tickers
        self.starting_balance = starting_balance
        self.balance = starting_balance
        self.balance_history: list[float] = [starting_balance]
        self.current_day: date | None = None
        self.total_days = 0
        self.days_done = 0
        self.trades: list[dict] = []  # recent trades for display
        self.approved = 0
        self.blocked = 0
        self.total_trades = 0
        self.peak_balance = starting_balance
        self.max_drawdown = 0.0
        self.last_signals: dict[str, dict] = {}  # ticker → signal summary
        self.status = "Initializing..."
        self.done = False
        self.run_id: str | None = None

    def record_trade(self, ticker: str, action: str, shares: float, price: float,
                     status: str, signals: dict, rationale: str, day: date):
        self.total_trades += 1
        entry = {
            "day": day,
            "ticker": ticker,
            "action": action,
            "shares": shares,
            "price": price,
            "status": status,
            "rationale": rationale[:60] if rationale else "",
            "signals": signals,
        }
        self.trades.append(entry)
        if len(self.trades) > 50:
            self.trades = self.trades[-50:]
        if status == "approved":
            self.approved += 1
        else:
            self.blocked += 1
        self.last_signals[ticker] = signals

    def record_balance(self, balance: float, day: date):
        self.balance = balance
        self.balance_history.append(balance)
        self.current_day = day
        self.peak_balance = max(self.peak_balance, balance)
        if self.peak_balance > 0:
            dd = (self.peak_balance - balance) / self.peak_balance * 100
            self.max_drawdown = max(self.max_drawdown, dd)


# ------------------------------------------------------------------ #
# Layout rendering
# ------------------------------------------------------------------ #

def _render(state: BacktestState) -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="main"),
        Layout(name="footer", size=3),
    )
    layout["main"].split_row(
        Layout(name="left", ratio=2),
        Layout(name="right", ratio=3),
    )
    layout["main"]["left"].split_column(
        Layout(name="equity", size=10),
        Layout(name="stats"),
    )

    # ── Header ──────────────────────────────────────────────────────
    pct = (state.balance - state.starting_balance) / state.starting_balance * 100
    day_str = state.current_day.isoformat() if state.current_day else "—"
    progress_str = f"Day {state.days_done}/{state.total_days}" if state.total_days else ""
    header_text = Text()
    header_text.append(f" ⚡ {state.name}", style="bold cyan")
    header_text.append(f"  {day_str}", style="dim")
    header_text.append(f"  {progress_str}", style="dim")
    header_text.append(f"  {state.status}", style="italic dim")
    layout["header"].update(Panel(header_text, style="cyan"))

    # ── Equity sparkline ────────────────────────────────────────────
    spark = _sparkline(state.balance_history, width=50)
    color = "green" if state.balance >= state.starting_balance else "red"
    equity_text = Text()
    equity_text.append(f"${state.balance:>12,.2f}  ", style=f"bold {color}")
    equity_text.append(_color_pct(pct))
    equity_text.append(f"\n\n[{color}]{spark}[/{color}]")
    layout["equity"].update(Panel(equity_text, title="[bold]Equity Curve[/bold]", border_style="dim"))

    # ── Stats panel ─────────────────────────────────────────────────
    stats = Table.grid(padding=(0, 2))
    stats.add_column(style="dim", justify="right")
    stats.add_column(style="bold")
    stats.add_row("Starting balance", f"${state.starting_balance:,.2f}")
    stats.add_row("Current balance", f"[{'green' if state.balance >= state.starting_balance else 'red'}]${state.balance:,.2f}[/]")
    stats.add_row("Return", _color_pct(pct))
    stats.add_row("Peak balance", f"${state.peak_balance:,.2f}")
    stats.add_row("Max drawdown", f"[{'red' if state.max_drawdown > 10 else 'yellow' if state.max_drawdown > 5 else 'green'}]{state.max_drawdown:.2f}%[/]")
    stats.add_row("Total trades", str(state.total_trades))
    stats.add_row("Approved / Blocked", f"[green]{state.approved}[/green] / [red]{state.blocked}[/red]")
    win_trades = [t for t in state.trades if t["status"] == "approved"]
    if state.approved > 0:
        stats.add_row("Approval rate", f"{state.approved / state.total_trades * 100:.0f}%")
    layout["stats"].update(Panel(stats, title="[bold]Stats[/bold]", border_style="dim"))

    # ── Trade log ───────────────────────────────────────────────────
    trade_table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold dim",
                        show_edge=False, padding=(0, 1))
    trade_table.add_column("Date", style="dim", width=11)
    trade_table.add_column("Ticker", width=6)
    trade_table.add_column("Action", width=8)
    trade_table.add_column("Shares", justify="right", width=8)
    trade_table.add_column("Price", justify="right", width=9)
    trade_table.add_column("Status", width=9)
    trade_table.add_column("Strategy signals", style="dim")

    recent = state.trades[-20:]
    for t in reversed(recent):
        action_style = "bold green" if t["action"] == "BUY" else "bold red"
        status_style = "green" if t["status"] == "approved" else "red"
        sigs = t.get("signals", {})
        sig_str = (
            f"dom={sigs.get('dominant_strategy','?')} "
            f"b={sigs.get('buy_count',0)}/s={sigs.get('sell_count',0)} "
            f"sharpe={sigs.get('sharpe',0):.2f}"
        ) if sigs else t.get("rationale", "")[:60]
        trade_table.add_row(
            t["day"].isoformat() if hasattr(t["day"], "isoformat") else str(t["day"]),
            t["ticker"],
            Text(t["action"], style=action_style),
            f"{t['shares']:.2f}",
            f"${t['price']:.2f}",
            Text(t["status"], style=status_style),
            sig_str,
        )

    if not recent:
        trade_table.add_row("—", "—", "—", "—", "—", "—", "[dim]No trades yet[/dim]")

    layout["right"].update(Panel(trade_table, title="[bold]Trade Log[/bold] (most recent first)", border_style="dim"))

    # ── Footer ──────────────────────────────────────────────────────
    tickers_str = "  ".join(f"[cyan]{t}[/cyan]" for t in state.tickers)
    footer_text = Text()
    footer_text.append(" Tickers: ")
    footer_text.append_text(Text.from_markup(tickers_str))
    if state.done:
        footer_text.append("  ✓ Complete", style="bold green")
    layout["footer"].update(Panel(footer_text, style="dim"))

    return layout


# ------------------------------------------------------------------ #
# Instrumented engine replay
# ------------------------------------------------------------------ #

def run_backtest_live(
    name: str,
    tickers: list[str],
    start: date,
    end: date,
    starting_balance: float = 5000.0,
    strategy: dict | None = None,
    refresh_rate: float = 4.0,
) -> str:
    """
    Run the backtest engine with live Rich terminal display.
    Returns the run_id.
    """
    from backtest.engine import BacktestEngine, DEFAULT_STRATEGY
    from rh_math.strategies import evaluate
    from agents.arbitrator import _compute_risk_label, _should_approve

    load_dotenv()
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    config = {**DEFAULT_STRATEGY, **(strategy or {})}

    state = BacktestState(name, tickers, starting_balance)
    engine = BacktestEngine(client)

    # Monkey-patch to intercept events from engine internals
    original_replay = engine._replay

    with Live(_render(state), refresh_per_second=refresh_rate, screen=True) as live:
        def _instrumented_replay(run_id, tickers, start, end, starting_balance, config):
            trading_days = engine._get_trading_days(tickers, start, end)
            state.total_days = len(trading_days)
            state.status = "Loading trading days..."
            live.update(_render(state))

            balance = starting_balance
            peak_balance = starting_balance
            positions: dict[str, dict] = {}
            total_trades = approved = blocked = 0
            pnl_list: list[float] = []

            for i, today in enumerate(trading_days):
                state.days_done = i + 1
                state.status = f"Processing {today.isoformat()}..."
                state.record_balance(balance, today)
                live.update(_render(state))

                # Close yesterday's positions
                if i > 0:
                    yesterday = trading_days[i - 1]
                    balance, closed_pnl = engine._close_positions(
                        run_id, positions, tickers, today, yesterday, balance, config
                    )
                    pnl_list.extend(closed_pnl)
                    state.record_balance(balance, today)

                # Drawdown check
                if balance < peak_balance:
                    dd = (peak_balance - balance) / peak_balance * 100
                    if dd > config["risk_max_drawdown_pct"]:
                        state.status = f"[red]Drawdown limit hit ({dd:.1f}%)[/red]"
                        live.update(_render(state))
                        break
                peak_balance = max(peak_balance, balance)

                all_snaps = {t: engine._build_snapshots(t, today, lookback_days=60) for t in tickers}

                for ticker in tickers:
                    snaps = all_snaps.get(ticker, [])
                    if not snaps:
                        continue

                    bundle = evaluate(ticker, snaps, all_snaps)
                    if not bundle.verdicts:
                        continue

                    action = engine._decide_action(bundle, config)
                    if action is None:
                        continue

                    sharpe = engine._extract_sharpe(bundle)
                    if sharpe is None:
                        continue
                    beta = engine._extract_beta(bundle)

                    position_size_pct = config["risk_max_per_trade_pct"] / 100
                    label = _compute_risk_label(
                        beta=max(beta, 0.5),
                        position_size_pct=position_size_pct,
                        vol_ceiling=config["risk_vol_ceiling"],
                        sharpe=sharpe,
                        min_sharpe=config["risk_min_sharpe"],
                    )
                    approved_trade = _should_approve(label, config["risk_min_label"]) and label != "BLOCKED"

                    today_row = engine._get_historical_row(ticker, today)
                    if not today_row:
                        continue

                    price = float(today_row["close"])
                    max_trade_value = balance * position_size_pct
                    shares = round(max_trade_value / price, 4) if price > 0 else 0
                    if shares <= 0:
                        continue

                    total_trades += 1
                    trade_status = "approved" if approved_trade else "blocked"

                    dominant = next(
                        (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                        bundle.verdicts[0],
                    )

                    insert_result = client.table("rht_backtest_trades").insert({
                        "run_id": run_id,
                        "ticker": ticker,
                        "date": today.isoformat(),
                        "action": action,
                        "shares": shares,
                        "price": price,
                        "signal_scores": {
                            "dominant_action": bundle.dominant_action,
                            "dominant_strategy": bundle.dominant_strategy,
                            "watchlist_score": bundle.watchlist_score,
                            "buy_count": bundle.buy_count,
                            "sell_count": bundle.sell_count,
                            "sharpe": sharpe,
                            "beta": beta,
                        },
                        "risk_label": label,
                        "status": trade_status,
                        "rationale": dominant.rationale,
                    }).execute()

                    state.record_trade(
                        ticker=ticker, action=action, shares=shares, price=price,
                        status=trade_status, signals={
                            "dominant_strategy": bundle.dominant_strategy,
                            "buy_count": bundle.buy_count,
                            "sell_count": bundle.sell_count,
                            "sharpe": round(sharpe, 3),
                            "risk_label": label,
                        },
                        rationale=dominant.rationale,
                        day=today,
                    )
                    live.update(_render(state))

                    if approved_trade:
                        approved += 1
                        if action == "BUY":
                            cost = shares * price
                            if cost <= balance:
                                balance -= cost
                                trade_id = insert_result.data[0]["id"] if insert_result.data else None
                                positions[ticker] = {
                                    "shares": shares, "cost_basis": price,
                                    "trade_id": trade_id, "open_date": today,
                                }
                    else:
                        blocked += 1

            # Close remaining open positions
            if trading_days:
                last_day = trading_days[-1]
                balance, final_pnl = engine._close_positions(
                    run_id, positions, tickers, last_day, last_day, balance, config
                )
                pnl_list.extend(final_pnl)

            wins = [p for p in pnl_list if p > 0]
            total_return_pct = (balance - starting_balance) / starting_balance * 100
            max_dd = engine._compute_max_drawdown(run_id)

            state.record_balance(balance, trading_days[-1] if trading_days else end)
            state.done = True
            state.status = f"Complete — {_pct_str(total_return_pct)}"
            live.update(_render(state))

            return {
                "final_balance": balance,
                "total_return_pct": total_return_pct,
                "win_rate_pct": (len(wins) / len(pnl_list) * 100) if pnl_list else 0.0,
                "max_drawdown_pct": max_dd,
                "total_trades": total_trades,
                "approved_trades": approved,
                "blocked_trades": blocked,
            }

        engine._replay = _instrumented_replay
        state.status = "Creating run record..."
        live.update(_render(state))

        run_id = engine.run(
            name=name,
            tickers=tickers,
            start=start,
            end=end,
            starting_balance=starting_balance,
            strategy=strategy,
        )
        state.run_id = run_id

    return run_id


def _pct_str(pct: float) -> str:
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.2f}%"


# ------------------------------------------------------------------ #
# CLI entrypoint
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run backtest with live terminal UI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  uv run python -m backtest.run
  uv run python -m backtest.run --tickers AAPL NVDA MSFT --start 2022-01-01 --end 2024-12-31
  uv run python -m backtest.run --seed --start 2020-01-01 --end 2024-12-31
  uv run python -m backtest.run --name "High conviction" --min-buy-conviction 0.5

Data depth (OHLCV + real macro via yfinance, free):
  AAPL, MSFT  → 1980s   |  SPY, VIX  → 1993   |  NVDA → 1999   |  TSLA → 2010
  (News is neutral-stubbed — no free historical news API exists)
        """,
    )
    parser.add_argument("--name", default="Backtest", help="Run name")
    parser.add_argument("--tickers", nargs="+", default=["AAPL", "NVDA", "MSFT", "TSLA", "SPY"])
    parser.add_argument("--start", default="2022-01-01", help="Start date YYYY-MM-DD")
    parser.add_argument("--end", default="2024-12-31", help="End date YYYY-MM-DD")
    parser.add_argument("--balance", type=float, default=5000.0, help="Starting balance")
    parser.add_argument("--seed", action="store_true", help="Seed historical data before running")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing rows when seeding")
    # Strategy overrides
    parser.add_argument("--min-sharpe", type=float, help="Minimum Sharpe ratio (default 0.5)")
    parser.add_argument("--max-drawdown", type=float, help="Max drawdown %% before halting (default 20)")
    parser.add_argument("--min-buy-conviction", type=float, help="Min buy conviction 0-1 (default 0.3)")
    parser.add_argument("--risk-label", choices=["LOW", "MEDIUM", "HIGH"], help="Min risk label to approve")
    args = parser.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)

    # Optional seed phase
    if args.seed:
        console.print(f"\n[bold cyan]Phase 1: Seeding historical data[/bold cyan]  {args.start} → {args.end}")
        from backtest.seeder import seed_historical
        from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn, TimeRemainingColumn

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            TimeRemainingColumn(),
            console=console,
        ) as prog:
            task_map = {t: prog.add_task(f"[cyan]{t}", total=None) for t in args.tickers}

            def seed_cb(ticker, done, total):
                prog.update(task_map[ticker], completed=done, total=total)

            seed_historical(
                tickers=args.tickers, start=start, end=end,
                overwrite=args.overwrite, progress_callback=seed_cb,
            )

        console.print("[green]Seeding complete.[/green]\n")

    # Build strategy overrides
    strategy = {}
    if args.min_sharpe is not None:
        strategy["risk_min_sharpe"] = args.min_sharpe
    if args.max_drawdown is not None:
        strategy["risk_max_drawdown_pct"] = args.max_drawdown
    if args.min_buy_conviction is not None:
        strategy["min_buy_conviction"] = args.min_buy_conviction
    if args.risk_label is not None:
        strategy["risk_min_label"] = args.risk_label

    console.print(f"\n[bold cyan]Phase 2: Running backtest[/bold cyan]  {args.name}")
    run_id = run_backtest_live(
        name=args.name,
        tickers=args.tickers,
        start=start,
        end=end,
        starting_balance=args.balance,
        strategy=strategy or None,
    )

    console.print(f"\n[bold green]Run ID:[/bold green] [dim]{run_id}[/dim]")
    console.print("[dim]Results stored in rht_backtest_runs + rht_backtest_trades[/dim]")
