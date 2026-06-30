"""
Compares multiple backtest runs and records learning opportunities.
Persists comparison results and extracted insights into rht_backtest_comparisons.
"""
import os
from datetime import date
from dotenv import load_dotenv
from supabase import create_client

from backtest.engine import BacktestEngine, DEFAULT_STRATEGY


class BacktestComparison:
    def __init__(self, client=None):
        if client is None:
            load_dotenv()
            client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
        self.client = client
        self.engine = BacktestEngine(client)

    def compare(
        self,
        name: str,
        tickers: list[str],
        start: date,
        end: date,
        strategy_variants: list[dict],
        starting_balance: float = 5000.0,
    ) -> dict:
        """
        Run each strategy variant as a separate backtest, then compare results.
        Returns comparison summary with winner and learnings.
        """
        run_ids = []
        run_stats = []

        for i, variant in enumerate(strategy_variants):
            label = variant.pop("_label", f"variant_{i+1}")
            merged = {**DEFAULT_STRATEGY, **variant}
            variant["_label"] = label  # restore

            print(f"\n[comparison] Running variant '{label}'...")
            run_id = self.engine.run(
                name=f"{name} — {label}",
                tickers=tickers,
                start=start,
                end=end,
                starting_balance=starting_balance,
                strategy=merged,
                description=f"Comparison variant: {label}",
            )
            run_ids.append(run_id)
            stats = self._fetch_run_stats(run_id)
            stats["label"] = label
            run_stats.append(stats)

        winner_idx, winner = self._pick_winner(run_stats)
        winner_id = run_ids[winner_idx] if winner else None
        learnings = self._extract_learnings(run_stats, strategy_variants)

        summary = {run["label"]: {k: v for k, v in run.items() if k != "label"} for run in run_stats}

        self.client.table("rht_backtest_comparisons").insert({
            "name": name,
            "run_ids": run_ids,
            "winner_run_id": winner_id,
            "summary": summary,
            "learnings": learnings,
        }).execute()

        # Persist learnings into agent memory so live agents can consume them
        self._persist_learnings(name, learnings, winner)

        print(f"\n[comparison] '{name}' complete.")
        print(f"  Winner: {winner['label'] if winner else 'none'}")
        print("  Learnings:")
        for l in learnings:
            print(f"    - {l}")

        return {
            "run_ids": run_ids,
            "winner_label": winner["label"] if winner else None,
            "winner_run_id": winner_id,
            "summary": summary,
            "learnings": learnings,
        }

    def _fetch_run_stats(self, run_id: str) -> dict:
        result = self.client.table("rht_backtest_runs").select(
            "total_return_pct,win_rate_pct,max_drawdown_pct,sharpe_ratio,total_trades,approved_trades,blocked_trades,strategy_config"
        ).eq("id", run_id).limit(1).execute()
        return result.data[0] if result.data else {}

    def _pick_winner(self, run_stats: list[dict]) -> tuple[int, dict | None]:
        """
        Pick winner by risk-adjusted return:
        score = total_return_pct - max_drawdown_pct * 0.5
        Returns (index_in_run_stats, winning_dict).
        """
        if not run_stats:
            return (-1, None)

        def score(r):
            ret = float(r.get("total_return_pct") or 0)
            dd = float(r.get("max_drawdown_pct") or 0)
            return ret - dd * 0.5

        best_idx = max(range(len(run_stats)), key=lambda i: score(run_stats[i]))
        return (best_idx, run_stats[best_idx])

    def _persist_learnings(self, comparison_name: str, learnings: list[str], winner: dict | None):
        """Write extracted learnings to rht_agent_memory and memory/learnings.md."""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        for learning in learnings:
            try:
                self.client.table("rht_agent_memory").insert({
                    "agent_name": "backtest_comparison",
                    "memory_type": "learning",
                    "content": f"[{comparison_name}] {learning}",
                    "session_id": None,  # cross-session — survives resets
                    "tags": ["backtest", "strategy_learning"],
                }).execute()
            except Exception:
                pass

        # Also append to the flat learnings.md for agent base injection
        try:
            stamp = now.strftime("%Y-%m-%d %H:%M")
            winner_label = winner["label"] if winner else "none"
            with open("memory/learnings.md", "a") as f:
                f.write(f"\n## {stamp} | backtest_comparison | session:None\n")
                f.write(f"**tags:** [backtest, strategy_learning]\n")
                f.write(f"Comparison '{comparison_name}' complete. Winner: {winner_label}.\n")
                for l in learnings:
                    f.write(f"- {l}\n")
        except OSError:
            pass

    def _extract_learnings(self, run_stats: list[dict], variants: list[dict]) -> list[str]:
        """
        Compare config params across runs and surface which settings correlated
        with better performance.
        """
        learnings = []
        if len(run_stats) < 2:
            return learnings

        sorted_runs = sorted(
            run_stats,
            key=lambda r: float(r.get("total_return_pct") or 0),
            reverse=True,
        )
        best = sorted_runs[0]
        worst = sorted_runs[-1]
        best_config = best.get("strategy_config") or {}
        worst_config = worst.get("strategy_config") or {}

        param_keys = [
            "buy_momentum_threshold", "sell_momentum_threshold",
            "risk_min_sharpe", "risk_vol_ceiling", "risk_max_per_trade_pct",
        ]

        for key in param_keys:
            bv = best_config.get(key)
            wv = worst_config.get(key)
            if bv is not None and wv is not None and bv != wv:
                learnings.append(
                    f"{key}={bv} (winner: {best['label']}, return {best.get('total_return_pct', 0):.1f}%) "
                    f"outperformed {key}={wv} ({worst['label']}, return {worst.get('total_return_pct', 0):.1f}%)"
                )

        # Note if blocking rate was high in losers
        best_block_rate = (
            (best.get("blocked_trades") or 0) / (best.get("total_trades") or 1) * 100
        )
        worst_block_rate = (
            (worst.get("blocked_trades") or 0) / (worst.get("total_trades") or 1) * 100
        )
        if worst_block_rate - best_block_rate > 20:
            learnings.append(
                f"High block rate ({worst_block_rate:.0f}%) in '{worst['label']}' correlated with lower returns — "
                f"consider loosening risk gates."
            )

        return learnings


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run backtest comparison across strategy variants")
    parser.add_argument("--tickers", nargs="+", default=["AAPL", "TSLA", "SPY"])
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="2023-12-31")
    parser.add_argument("--balance", type=float, default=5000.0)
    args = parser.parse_args()

    variants = [
        {"_label": "conservative", "buy_momentum_threshold": 0.65, "risk_min_sharpe": 0.8},
        {"_label": "moderate", "buy_momentum_threshold": 0.55, "risk_min_sharpe": 0.5},
        {"_label": "aggressive", "buy_momentum_threshold": 0.52, "risk_min_sharpe": 0.3},
    ]

    cmp = BacktestComparison()
    result = cmp.compare(
        name="Strategy comparison 2023",
        tickers=args.tickers,
        start=date.fromisoformat(args.start),
        end=date.fromisoformat(args.end),
        strategy_variants=variants,
        starting_balance=args.balance,
    )
