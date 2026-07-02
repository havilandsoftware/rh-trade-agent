"""
Multi-run simulator: runs a 3-year backtest repeatedly, learning from each run
and adapting strategy config for the next. Each run replays at a configurable
speed (days/second). Extracts learnings after every run and feeds them into the
next run's config.

Goal: reach $1,000,000 from a starting balance while minimising tax
(prefer long-term holds, accumulate short-term losses to offset gains).

Usage:
    uv run python -m backtest.simulator
    uv run python -m backtest.simulator --runs 5 --speed 30 --balance 5000
    uv run python -m backtest.simulator --speed 1  # 1 day/sec, very visual
"""
import os
import time
import json
import argparse
from datetime import date, timedelta
from dotenv import load_dotenv
from supabase import create_client

from rich.console import Console
from rich.live import Live
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

load_dotenv()
console = Console()

TARGET_BALANCE = 1_000_000.0
TICKERS = [
    # Mega-cap tech
    "AAPL", "NVDA", "MSFT", "TSLA", "AMZN", "GOOGL", "META",
    # Semiconductors & hardware
    "AMD", "INTC", "AVGO", "QCOM", "MU",
    # Financials
    "JPM", "BRK-B", "V", "GS", "BAC", "MS",
    # Healthcare / biotech
    "UNH", "JNJ", "LLY", "ABBV", "PFE",
    # Energy & industrials
    "XOM", "CVX", "BA", "HON", "CAT",
    # Consumer & retail
    "WMT", "COST", "HD", "NKE", "DIS",
    # Communications & streaming
    "NFLX", "T", "CMCSA",
    # Broad market
    "SPY", "QQQ",
]

# Russell 1000 — top ~1000 US stocks by market cap (as of 2024) — used with --sp500 flag
SP500_TICKERS = [
    # Large-cap core (S&P 500)
    "MMM","AOS","ABT","ABBV","ACN","ADBE","AMD","AES","AFL","A","APD","ABNB",
    "AKAM","ALB","ARE","ALGN","ALLE","LNT","ALL","GOOGL","GOOG","MO","AMZN",
    "AMCR","AEE","AAL","AEP","AXP","AIG","AMT","AWK","AMP","AME","AMGN","APH",
    "ADI","ANSS","AON","APA","AAPL","AMAT","APTV","ACGL","ADM","ANET","AJG",
    "AIZ","T","ATO","ADSK","ADP","AZO","AVB","AVY","AXON","BKR","BALL","BAC",
    "BK","BBWI","BAX","BDX","WRB","BBY","BIO","TECH","BIIB","BLK","BX","BA",
    "BSX","BMY","AVGO","BR","BRO","BF-B","BLDR","BG","CDNS","CZR","CPT",
    "CPB","COF","CAH","KMX","CCL","CARR","CAT","CBOE","CBRE","CDW","CE","COR",
    "CNC","CDAY","CF","CRL","SCHW","CHTR","CVX","CMG","CB","CHD","CI",
    "CINF","CTAS","CSCO","C","CFG","CLX","CME","CMS","KO","CTSH","CL","CMCSA",
    "CAG","COP","ED","STZ","CEG","COO","CPRT","GLW","CTVA","CSGP","COST","CTRA",
    "CCI","CSX","CMI","CVS","DHI","DHR","DRI","DVA","DECK","DE","DELL",
    "DAL","DVN","DXCM","FANG","DLR","DFS","DG","DLTR","D","DPZ","DOV","DOW",
    "DTE","DUK","DD","EMN","ETN","EBAY","ECL","EIX","EW","EA","ELV","LLY","EMR",
    "ENPH","ETR","EOG","EPAM","EQT","EFX","EQIX","EQR","ESS","EL","ETSY","EG",
    "ES","EXC","EXPE","EXPD","EXR","XOM","FFIV","FDS","FICO","FAST",
    "FRT","FDX","FIS","FITB","FSLR","FE","FI","FLT","FMC","F","FTNT","FTV",
    "FOXA","FOX","BEN","FCX","GRMN","IT","GE","GEHC","GEN","GNRC","GD",
    "GIS","GM","GPC","GILD","GS","HAL","HIG","HAS","HCA","DOC","HSIC","HSY",
    "HES","HPE","HLT","HOLX","HD","HON","HRL","HST","HWM","HPQ","HUBB","HUM",
    "HBAN","HII","IBM","IEX","IDXX","ITW","INCY","IR","PODD","INTC","ICE","IFF",
    "IP","IPG","INTU","ISRG","IVZ","INVH","IQV","IRM","JKHY","J","JBL",
    "JNPR","K","KVUE","KDP","KEY","KEYS","KMB","KIM","KMI","KLAC","KHC","KR",
    "LHX","LH","LRCX","LW","LVS","LDOS","LEN","LIN","LYV","LKQ","LMT","L",
    "LOW","LULU","LYB","MTB","MRO","MPC","MKTX","MAR","MMC","MLM","MAS","MA",
    "MTCH","MKC","MCD","MCK","MDT","MRK","META","MET","MTD","MGM","MCHP","MU",
    "MSFT","MAA","MRNA","MHK","MOH","TAP","MDLZ","MPWR","MNST","MCO","MS","MOS",
    "MSI","MSCI","NDAQ","NTAP","NFLX","NEM","NWSA","NWS","NEE","NKE","NI","NDSN",
    "NSC","NTRS","NOC","NCLH","NRG","NUE","NVDA","NVR","NXPI","ORLY","OXY","ODFL",
    "OMC","ON","OKE","ORCL","OTIS","PCAR","PKG","PLTR","PH","PAYX","PAYC","PYPL",
    "PNR","PEP","PFE","PCG","PM","PSX","PNW","PNC","POOL","PPG","PPL","PFG","PG",
    "PGR","PLD","PRU","PEG","PTC","PSA","PHM","PWR","QCOM","DGX","RL",
    "RJF","RTX","O","REG","REGN","RF","RSG","RMD","RVTY","ROK","ROL","ROP","ROST",
    "RCL","SPGI","CRM","SBAC","SLB","STX","SRE","NOW","SHW","SPG","SWKS","SJM",
    "SW","SNA","SO","LUV","SWK","SBUX","STT","STLD","STE","SYK",
    "SYF","SNPS","SYY","TMUS","TROW","TTWO","TPR","TRGP","TGT","TEL","TDY","TFX",
    "TER","TSLA","TXN","TXT","TMO","TJX","TSCO","TT","TDG","TRV","TRMB","TFC",
    "TYL","TSN","USB","UBER","UDR","ULTA","UNP","UAL","UPS","URI","UNH","UHS",
    "VLO","VTR","VRSN","VRSK","VZ","VRTX","VTRS","VICI","V","VST","VMC",
    "WAB","WBA","WMT","DIS","WM","WAT","WEC","WFC","WELL","WST",
    "WDC","WY","WHR","WMB","WTW","GWW","WYNN","XEL","XYL","YUM","ZBRA","ZBH","ZTS",
    # Mid-cap extension to ~1000 (Russell 1000 additions)
    "ACHC","ACM","ACIW","ACR","AEG","AEHR","AEI","AEIS","AER","AEX",
    "AGCO","AGNC","AGO","AGYS","AHH","AHT","AI","AIRC","AIRT","AIT",
    "AKA","AKBA","AKRO","AL","ALEC","ALEX","ALG","ALGT","ALIT","ALLO",
    "ALNY","ALRM","ALSN","ALTA","ALTG","ALTR","ALUS","AM","AMAG","AMBC",
    "AMCX","AMEH","AMG","AMKR","AMPH","AMR","AMRN","AMSF","AMT","AMTB",
    "AMWD","AN","ANDE","ANGI","ANF","ANIP","ANIK","ANV","AOSL","AP",
    "APAM","APEI","APLS","APOG","APPF","APPN","APPS","APT","APTV","AR",
    "ARC","ARCH","ARCO","ARCT","ARDX","ARGO","ARIS","ARKR","AROC","ARQT",
    "ARRY","ARTNA","ARTW","ARW","ARWR","ASAI","ASGN","ASH","ASIX","ASO",
    "ASPS","ASR","ASTE","ATEN","ATEX","ATGE","ATI","ATNI","ATO","ATOS",
    "ATRC","ATRI","ATR","ATTO","ATW","ATXS","AU","AVA","AVAV","AVDX","AVNS",
    "AVNT","AVPT","AVT","AXNX","AX","AXTA","AY","AYI","AYX","AZZ",
    "B","BANC","BANF","BANR","BBIO","BCAL","BCEI","BCO","BCRX","BCYC",
    "BDN","BEAM","BECN","BEN","BEPC","BERW","BFH","BGC","BGFV","BGNE",
    "BGSF","BHC","BHVN","BJ","BJRI","BKD","BKDT","BKNG","BKU","BLBD",
    "BLCO","BLD","BLFS","BLFQ","BLKB","BLX","BMRN","BNED","BNST","BOH",
    "BOOT","BORR","BOX","BPMC","BPRN","BRBR","BRC","BRFS","BRKL","BRP",
    "BSIG","BSM","BSRR","BTU","BURL","BUSE","BWA","BWEN","BXP","BY",
    "CABO","CACI","CAKE","CALX","CAMP","CAMT","CASH","CASS","CATO","CBAM",
    "CBL","CBPO","CBRE","CBRL","CC","CCCS","CCEP","CCI","CCK","CDAY",
    "CDK","CDMO","CDNA","CDNS","CDRE","CDS","CDW","CE","CECO","CEG",
    "CENX","CEVA","CF","CFFI","CFFN","CFR","CGEM","CHCO","CHDN","CHGG",
    "CHKP","CHX","CINF","CIR","CIVB","CIX","CKH","CKPT","CL","CLAR",
    "CLBT","CLFD","CLH","CLNE","CLPT","CLVT","CLW","CMC","CMCO","CMGE",
    "CMLS","CNH","CNK","CNO","CNS","CNXN","COHU","COLB","COLM","COMM",
    "COOP","CORT","COWN","CPF","CPNG","CPRX","CPT","CR","CRGY","CRIS",
    "CRK","CROX","CRSP","CRUS","CRWD","CSGS","CSGP","CSII","CSISX","CSL",
    "CSTM","CSTR","CSV","CSWI","CTLT","CTLP","CTRI","CUBI","CUK","CULP",
    "CURI","CURV","CUZ","CVI","CVLG","CVNA","CWH","CWT","CXM","CXSE",
    "CXT","CYBR","CYCN","CYH","CYTK",
]

# Param search space — simulator nudges these between runs based on learnings
# Extended to cover more mathematical dimensions:
#   z_score_*    — statistics strategy mean-reversion thresholds
#   momentum_*   — calculus strategy trend sensitivity
#   rsi_*        — indicator RSI overbought/oversold bounds
#   bb_*         — Bollinger Band width and mean-reversion trigger
#   sentiment_*  — VADER sentiment gating thresholds
#   sector_*     — sector rotation strength weighting
#   position_*   — portfolio construction rules
PARAM_BOUNDS = {
    # Risk / conviction gates
    "min_buy_conviction":       (0.15, 0.75),
    "risk_min_sharpe":          (0.2, 1.5),
    "risk_max_per_trade_pct":   (2.0, 12.0),
    "risk_max_drawdown_pct":    (8.0, 40.0),
    "min_sell_strategies":      (1, 4),
    "min_hold_days":            (0, 400),
    # Mean-reversion (statistics strategy)
    "z_score_buy_threshold":    (-3.0, -0.8),   # how oversold to trigger BUY
    "z_score_sell_threshold":   (0.8, 3.0),     # how overbought to trigger SELL
    # Momentum (calculus strategy)
    "momentum_min":             (0.001, 0.02),   # minimum momentum magnitude to act
    "acceleration_weight":      (0.5, 2.0),      # weight of 2nd derivative signal
    # RSI bounds (indicators strategy)
    "rsi_oversold":             (20.0, 40.0),    # default 30
    "rsi_overbought":           (60.0, 80.0),    # default 70
    # Bollinger Bands (indicators strategy)
    "bb_entry_pct_b":           (0.05, 0.30),    # entry when %B < this (oversold)
    "bb_exit_pct_b":            (0.70, 0.95),    # exit when %B > this (overbought)
    # Sentiment gating
    "sentiment_buy_floor":      (0.40, 0.65),    # min sentiment score to allow BUY
    "sentiment_sell_ceiling":   (0.35, 0.60),    # max sentiment score to allow SELL
    # Portfolio construction
    "max_positions":            (5, 30),         # max concurrent holdings
    "position_size_mode":       (0, 2),          # 0=fixed%, 1=Kelly, 2=vol-parity (int)
}

BASE_STRATEGY = {
    "min_buy_conviction": 0.3,
    "min_sell_strategies": 1,
    "risk_min_sharpe": 0.5,
    "risk_vol_ceiling": 0.85,
    "risk_min_label": "HIGH",
    "risk_max_per_trade_pct": 5.0,
    "risk_max_drawdown_pct": 20.0,
    "min_hold_days": 0,
    # Extended defaults
    "z_score_buy_threshold": -1.5,
    "z_score_sell_threshold": 2.0,
    "momentum_min": 0.005,
    "acceleration_weight": 1.0,
    "rsi_oversold": 30.0,
    "rsi_overbought": 70.0,
    "bb_entry_pct_b": 0.2,
    "bb_exit_pct_b": 0.8,
    "sentiment_buy_floor": 0.52,
    "sentiment_sell_ceiling": 0.48,
    "max_positions": 15,
    "position_size_mode": 0,
}


# ─── Learning extraction ───────────────────────────────────────────────────────

def extract_learnings(client, run_id: str, run_stats: dict, prev_stats: dict | None) -> list[str]:
    """Analyse a completed run and produce a list of learning strings."""
    learnings = []
    ret = run_stats.get("total_return_pct", 0)
    dd = run_stats.get("max_drawdown_pct", 0)
    wr = run_stats.get("win_rate_pct", 0)
    approved = run_stats.get("approved_trades", 0)
    blocked = run_stats.get("blocked_trades", 0)
    config = run_stats.get("strategy_config", {})

    # Compare to previous run
    if prev_stats:
        prev_ret = prev_stats.get("total_return_pct", 0)
        delta = ret - prev_ret
        if delta > 0:
            learnings.append(
                f"Return improved by {delta:.2f}pp vs prior run. "
                f"Config that improved: min_buy_conviction={config.get('min_buy_conviction')}, "
                f"risk_min_sharpe={config.get('risk_min_sharpe')}."
            )
        else:
            learnings.append(
                f"Return declined by {abs(delta):.2f}pp vs prior run — reverting toward prior config."
            )

    # Drawdown analysis
    if dd > 15:
        learnings.append(
            f"High drawdown ({dd:.1f}%) — tighten risk_min_sharpe or reduce risk_max_per_trade_pct."
        )
    elif dd < 3:
        learnings.append(
            f"Low drawdown ({dd:.1f}%) with return {ret:.1f}% — may have room to increase position size."
        )

    # Win rate
    if wr < 45:
        learnings.append(
            f"Win rate {wr:.1f}% is below 45% — raise min_buy_conviction to filter weak signals."
        )
    elif wr > 65:
        learnings.append(
            f"Win rate {wr:.1f}% is strong — strategy conviction thresholds are well-calibrated."
        )

    # Block rate
    total = approved + blocked
    block_rate = blocked / total * 100 if total > 0 else 0
    if block_rate > 25:
        learnings.append(
            f"Block rate {block_rate:.0f}% is high — risk gates may be too conservative, "
            f"consider loosening risk_min_sharpe or risk_min_label."
        )

    # Tax efficiency: check long-term vs short-term split from description
    desc = run_stats.get("description", "")
    if "LT gains" in desc:
        try:
            lt_part = desc.split("LT gains: $")[1].split(" ")[0]
            st_part = desc.split("ST gains: $")[1].split(" ")[0]
            lt_val = float(lt_part)
            st_val = float(st_part)
            if st_val > 0 and lt_val / (st_val + lt_val) < 0.2:
                learnings.append(
                    f"Only {lt_val/(st_val+lt_val)*100:.0f}% of gains are long-term — "
                    f"holding positions longer reduces tax burden significantly."
                )
            elif lt_val > st_val:
                learnings.append(
                    f"Good tax efficiency: {lt_val/(st_val+lt_val)*100:.0f}% of gains are long-term "
                    f"(taxed at ~25% vs ~42% short-term)."
                )
        except (IndexError, ValueError):
            pass

    # Strategy dominance from trades
    try:
        trades = client.table("rht_backtest_trades").select(
            "signal_scores"
        ).eq("run_id", run_id).eq("status", "approved").limit(200).execute()
        dom_counts: dict[str, int] = {}
        for tr in (trades.data or []):
            ss = tr.get("signal_scores") or {}
            dom = ss.get("dominant_strategy", "unknown")
            dom_counts[dom] = dom_counts.get(dom, 0) + 1
        if dom_counts:
            top = max(dom_counts, key=dom_counts.get)
            pct = dom_counts[top] / sum(dom_counts.values()) * 100
            learnings.append(
                f"Dominant strategy: {top} ({pct:.0f}% of approved trades). "
                + (f"Other strategies: {', '.join(f'{k}:{v}' for k,v in dom_counts.items() if k != top)}.")
            )
    except Exception:
        pass

    return learnings


def _curve_distance(hist_a: list[float], hist_b: list[float]) -> float:
    """
    DTW-lite: normalised L2 distance between two equity curves resampled to 100 points.
    Returns 0 for identical shapes, higher for more divergent trajectories.
    """
    import numpy as np

    def _resample(h, n=100):
        if len(h) < 2:
            return [0.0] * n
        h = np.array(h, dtype=float)
        # Normalise to [0,1] so scale differences don't dominate
        rng = h.max() - h.min()
        if rng > 0:
            h = (h - h.min()) / rng
        idxs = np.linspace(0, len(h) - 1, n)
        return np.interp(idxs, np.arange(len(h)), h)

    a = _resample(hist_a)
    b = _resample(hist_b)
    return float(np.mean(np.abs(np.array(a) - np.array(b))))


def compare_run_shapes(run_history: list[dict]) -> dict:
    """
    Compute pairwise shape distances between all run equity curves.
    Returns {mean_distance, min_distance, max_distance, most_similar_pair, most_divergent_pair}.
    A mean_distance < 0.05 means the runs are nearly identical — signal to explore harder.
    """
    import numpy as np
    histories = [r.get("balance_history", []) for r in run_history if r.get("balance_history")]
    if len(histories) < 2:
        return {"mean_distance": 0.0, "min_distance": 0.0, "max_distance": 0.0}

    distances = []
    pairs = []
    for i in range(len(histories)):
        for j in range(i + 1, len(histories)):
            d = _curve_distance(histories[i], histories[j])
            distances.append(d)
            pairs.append((i, j, d))

    distances = np.array(distances)
    most_similar = min(pairs, key=lambda p: p[2])
    most_divergent = max(pairs, key=lambda p: p[2])
    return {
        "mean_distance": round(float(distances.mean()), 4),
        "min_distance": round(float(distances.min()), 4),
        "max_distance": round(float(distances.max()), 4),
        "most_similar_pair": (most_similar[0], most_similar[1]),
        "most_divergent_pair": (most_divergent[0], most_divergent[1]),
        "n_runs": len(histories),
    }


def adapt_strategy(current: dict, learnings: list[str], run_history: list[dict]) -> dict:
    """
    Adaptive strategy evolution with exploration budget.

    Algorithm (in priority order):
    1. ESCAPE: if last N runs are converging (small shape distance), inject large random
       perturbation across all params — escape local optimum
    2. REVERT + EXPLORE: if last run degraded vs best-ever, revert toward best but add
       controlled noise so we don't re-trace the same path
    3. EXPLOIT: if improving, apply learning nudges AND continue gradient in same direction
       with momentum, plus small exploration noise on non-critical params

    Step sizes are proportional to the param range (10–30% of range), not fixed tiny nudges.
    """
    import random
    import numpy as np

    rng = random.Random()  # unseeded — intentionally different each call

    next_config = dict(current)

    def _range_frac(key: str, frac: float) -> float:
        lo, hi = PARAM_BOUNDS[key]
        return (hi - lo) * frac

    def _clamp(key: str, val):
        lo, hi = PARAM_BOUNDS[key]
        if isinstance(val, float):
            return round(max(lo, min(hi, val)), 3)
        return max(int(lo), min(int(hi), int(val)))

    def _apply_learning_nudges(cfg: dict, learnings: list[str], scale: float = 1.0) -> dict:
        for learning in learnings:
            if "win rate" in learning and "below 45%" in learning:
                cfg["min_buy_conviction"] = _clamp(
                    "min_buy_conviction",
                    cfg.get("min_buy_conviction", 0.3) + _range_frac("min_buy_conviction", 0.15 * scale),
                )
            if "High drawdown" in learning:
                cfg["risk_min_sharpe"] = _clamp(
                    "risk_min_sharpe",
                    cfg.get("risk_min_sharpe", 0.5) + _range_frac("risk_min_sharpe", 0.15 * scale),
                )
                cfg["risk_max_per_trade_pct"] = _clamp(
                    "risk_max_per_trade_pct",
                    cfg.get("risk_max_per_trade_pct", 5.0) - _range_frac("risk_max_per_trade_pct", 0.1 * scale),
                )
            if "room to increase position size" in learning:
                cfg["risk_max_per_trade_pct"] = _clamp(
                    "risk_max_per_trade_pct",
                    cfg.get("risk_max_per_trade_pct", 5.0) + _range_frac("risk_max_per_trade_pct", 0.12 * scale),
                )
            if "too conservative" in learning or "Block rate" in learning:
                cfg["risk_min_sharpe"] = _clamp(
                    "risk_min_sharpe",
                    cfg.get("risk_min_sharpe", 0.5) - _range_frac("risk_min_sharpe", 0.12 * scale),
                )
                cfg["min_buy_conviction"] = _clamp(
                    "min_buy_conviction",
                    cfg.get("min_buy_conviction", 0.3) - _range_frac("min_buy_conviction", 0.08 * scale),
                )
            if "holding positions longer" in learning:
                current_hold = cfg.get("min_hold_days", 0)
                steps = [0, 30, 90, 180, 270, 365]
                next_step = next((s for s in steps if s > current_hold), 365)
                cfg["min_hold_days"] = _clamp("min_hold_days", next_step)
            if "Return improved" in learning:
                # Amplify: push conviction lower to let more signals through
                cfg["min_buy_conviction"] = _clamp(
                    "min_buy_conviction",
                    cfg.get("min_buy_conviction", 0.3) - _range_frac("min_buy_conviction", 0.05 * scale),
                )
            if "win rate" in learning and "strong" in learning:
                # High win rate — we can afford bigger position sizing
                cfg["risk_max_per_trade_pct"] = _clamp(
                    "risk_max_per_trade_pct",
                    cfg.get("risk_max_per_trade_pct", 5.0) + _range_frac("risk_max_per_trade_pct", 0.08 * scale),
                )
        return cfg

    def _add_noise(cfg: dict, noise_frac: float) -> dict:
        """Add Gaussian noise (fraction of param range) to all params."""
        for key, (lo, hi) in PARAM_BOUNDS.items():
            val = cfg.get(key, BASE_STRATEGY.get(key, lo))
            sigma = (hi - lo) * noise_frac
            if isinstance(val, float):
                cfg[key] = _clamp(key, val + rng.gauss(0, sigma))
            else:
                cfg[key] = _clamp(key, int(val + rng.gauss(0, sigma)))
        return cfg

    def _random_restart(cfg: dict, anchor_frac: float = 0.3) -> dict:
        """
        Random restart: sample each param uniformly from its full range,
        then pull anchor_frac back toward base to avoid extreme configs.
        """
        for key, (lo, hi) in PARAM_BOUNDS.items():
            base = BASE_STRATEGY.get(key, (lo + hi) / 2)
            sample = rng.uniform(lo, hi)
            blended = base + (1 - anchor_frac) * (sample - base)
            if isinstance(base, float):
                cfg[key] = _clamp(key, blended)
            else:
                cfg[key] = _clamp(key, int(blended))
        return cfg

    n = len(run_history)

    if n == 0:
        return _apply_learning_nudges(next_config, learnings)

    # ── Detect convergence: measure shape similarity of recent runs ─────────
    recent_history = run_history[-4:] if n >= 4 else run_history
    # Use balance_history stored per-run if available; else approximate from stats
    shape_info = compare_run_shapes(recent_history)
    mean_dist = shape_info.get("mean_distance", 1.0)
    converging = (n >= 3) and (mean_dist < 0.06)  # curves too similar — stuck

    # ── Best run ever ───────────────────────────────────────────────────────
    best = max(run_history, key=lambda r: r.get("total_return_pct", 0))
    best_ret = best.get("total_return_pct", 0)
    best_cfg = best.get("strategy_config") or {}

    last = run_history[-1]
    last_ret = last.get("total_return_pct", 0)
    prev_ret = run_history[-2].get("total_return_pct", 0) if n >= 2 else 0

    # How many consecutive runs have been below the best?
    consecutive_failures = 0
    for r in reversed(run_history):
        if r.get("total_return_pct", 0) < best_ret - 1.0:
            consecutive_failures += 1
        else:
            break

    # ── Decision tree ────────────────────────────────────────────────────────

    if converging or consecutive_failures >= 3:
        # ESCAPE: random restart with moderate anchor toward base
        # The more consecutive failures, the wilder the restart
        anchor = max(0.1, 0.5 - consecutive_failures * 0.1)
        next_config = _random_restart(next_config, anchor_frac=anchor)
        # Still apply learnings so we don't lose domain knowledge
        _apply_learning_nudges(next_config, learnings, scale=0.5)

    elif last_ret < prev_ret and last_ret < best_ret:
        # REVERT toward best + noise so we explore around it
        for key in PARAM_BOUNDS:
            cur_val = current.get(key, BASE_STRATEGY.get(key, 0))
            best_val = best_cfg.get(key, cur_val)
            if isinstance(cur_val, float):
                next_config[key] = round(cur_val + 0.55 * (best_val - cur_val), 3)
            else:
                next_config[key] = best_val
        _add_noise(next_config, noise_frac=0.08)
        _apply_learning_nudges(next_config, learnings, scale=0.7)

    else:
        # EXPLOIT: apply learning nudges with momentum
        # Momentum: if we improved last step, nudge harder in same direction
        momentum = 1.0 + max(0.0, (last_ret - prev_ret) / 5.0)  # up to 2x scale
        _apply_learning_nudges(next_config, learnings, scale=min(2.0, momentum))
        # Small exploration noise on secondary params (don't destabilize what's working)
        for key in ["min_buy_conviction", "risk_max_drawdown_pct"]:
            if key in next_config:
                val = next_config[key]
                next_config[key] = _clamp(key, val + rng.gauss(0, _range_frac(key, 0.04)))

    # Clamp all to bounds
    for key, (lo, hi) in PARAM_BOUNDS.items():
        if key in next_config:
            next_config[key] = _clamp(key, next_config[key])

    return next_config


# ─── Terminal UI ───────────────────────────────────────────────────────────────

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
    if pct < 0:
        return f"[red]{pct:.2f}%[/red]"
    return f"[dim]{pct:.2f}%[/dim]"


def _render_sim(sim_state: dict) -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="main"),
        Layout(name="learnings", size=10),
    )
    layout["main"].split_row(
        Layout(name="left", ratio=2),
        Layout(name="right", ratio=3),
    )
    layout["main"]["left"].split_column(
        Layout(name="equity", size=10),
        Layout(name="config"),
    )

    # Header
    run_n = sim_state.get("run_number", 1)
    total_runs = sim_state.get("total_runs", "?")
    day_str = sim_state.get("current_day", "—")
    status = sim_state.get("status", "")
    balance = sim_state.get("balance", 0)
    start_bal = sim_state.get("start_balance", 5000)
    pct = (balance - start_bal) / start_bal * 100 if start_bal else 0
    goal_pct = balance / TARGET_BALANCE * 100

    header = Text()
    header.append(f" ⚡ Simulator", style="bold cyan")
    header.append(f"  Run {run_n}/{total_runs}", style="bold white")
    header.append(f"  {day_str}", style="dim")
    header.append(f"  {status}", style="italic dim")
    header.append(f"  Goal: {goal_pct:.2f}% of $1M", style="bold yellow")
    layout["header"].update(Panel(header, style="cyan"))

    # Equity
    hist = sim_state.get("balance_history", [start_bal])
    spark = _sparkline(hist, width=50)
    color = "green" if balance >= start_bal else "red"
    eq_text = Text()
    eq_text.append(f"${balance:>12,.2f}  ", style=f"bold {color}")
    eq_text.append(_color_pct(pct))
    eq_text.append(f"\n\n[{color}]{spark}[/{color}]")
    layout["equity"].update(Panel(eq_text, title="[bold]Equity[/bold]", border_style="dim"))

    # Config panel
    cfg = sim_state.get("strategy_config", {})
    cfg_table = Table.grid(padding=(0, 2))
    cfg_table.add_column(style="dim", justify="right")
    cfg_table.add_column(style="cyan")
    hold = cfg.get("min_hold_days", 0)
    hold_str = f"{hold}d" if hold < 365 else f"{hold}d (LT)"
    cfg_table.add_row("conviction", f"{cfg.get('min_buy_conviction', '?')}")
    cfg_table.add_row("sharpe gate", f"{cfg.get('risk_min_sharpe', '?')}")
    cfg_table.add_row("position%", f"{cfg.get('risk_max_per_trade_pct', '?')}%")
    cfg_table.add_row("max drawdown", f"{cfg.get('risk_max_drawdown_pct', '?')}%")
    cfg_table.add_row("min hold", hold_str)
    layout["config"].update(Panel(cfg_table, title="[bold]Strategy Config[/bold]", border_style="dim"))

    # Run history table
    history = sim_state.get("run_history", [])
    hist_table = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold dim",
                       show_edge=False, padding=(0, 1))
    hist_table.add_column("#", width=3, style="dim")
    hist_table.add_column("Period", width=22)
    hist_table.add_column("Return", justify="right", width=9)
    hist_table.add_column("Win%", justify="right", width=6)
    hist_table.add_column("DD%", justify="right", width=6)
    hist_table.add_column("ST tax", justify="right", width=9)
    hist_table.add_column("LT tax", justify="right", width=9)
    hist_table.add_column("After-tax", justify="right", width=10)
    hist_table.add_column("Final bal", justify="right", width=12)

    for i, r in enumerate(history[-10:], 1):
        ret = r.get("total_return_pct", 0)
        ret_style = "green" if ret > 0 else "red"
        desc = r.get("description", "")
        st_tax = lt_tax = after_tax = "—"
        try:
            if "ST gains" in desc:
                st_tax = "$" + desc.split("tax ~$")[1].split(")")[0]
                lt_tax = "$" + desc.split("tax ~$")[2].split(")")[0]
                after_tax = "$" + desc.split("Net after-tax: $")[1]
        except (IndexError, ValueError):
            pass
        hist_table.add_row(
            str(i),
            f"{r.get('start_date','')} → {r.get('end_date','')}",
            Text(f"{ret:+.2f}%", style=ret_style),
            f"{r.get('win_rate_pct', 0):.1f}%",
            f"{r.get('max_drawdown_pct', 0):.1f}%",
            st_tax,
            lt_tax,
            after_tax,
            f"${r.get('final_balance', 0):,.2f}",
        )

    if not history:
        hist_table.add_row("—", "—", "—", "—", "—", "—", "—", "—", "—")

    layout["right"].update(Panel(hist_table, title="[bold]Run History[/bold]", border_style="dim"))

    # Learnings feed (entries are 4-tuples: session, run, text, db_id)
    all_learnings = sim_state.get("all_learnings", [])
    total_learnings = len(all_learnings)
    recent = all_learnings[-8:] if all_learnings else []
    current_session = sim_state.get("session_number", 1)
    learn_text = Text()
    for entry in reversed(recent):
        s_num, r_num, learning_text, _db_id = entry[0], entry[1], entry[2], entry[3] if len(entry) > 3 else None
        is_prior = s_num < current_session
        label_style = "dim cyan" if is_prior else "bold cyan"
        prefix = f"[S{s_num}·R{r_num}] " if is_prior else f"[Session {s_num} · Run {r_num}] "
        learn_text.append(prefix, style=label_style)
        learn_text.append(learning_text + "\n", style="dim")
    if not recent:
        learn_text.append("Learnings will appear after the first run completes.", style="dim")
    feed_title = f"[bold]Learnings Feed[/bold] [dim]({total_learnings} total)[/dim]"
    layout["learnings"].update(Panel(learn_text, title=feed_title, border_style="dim"))

    return layout


# ─── Persistent state helpers ─────────────────────────────────────────────────

def _load_prior_state(client) -> dict:
    """
    Load all prior learnings and completed run records from the DB.
    Returns:
      {
        "learnings":   [(run_number, text), ...],   oldest first
        "run_history": [run_dict, ...],             last 20 runs
        "last_config": dict | None                  strategy config of most recent run
      }
    """
    # Learnings — stored as "[Session S · Run R] text"  (or legacy "[Sim Run N] text")
    learnings: list[tuple[int, int, str]] = []  # (session, run, text)
    try:
        rows = (
            client.table("rht_agent_memory")
            .select("id,content,created_at")
            .eq("agent_name", "simulator")
            .eq("memory_type", "learning")
            .order("created_at")
            .limit(500)
            .execute()
        )
        for row in (rows.data or []):
            content = row.get("content", "")
            row_id = row.get("id", "")
            if content.startswith("[Session "):
                try:
                    # "[Session S · Run R] text"
                    header = content.split("]")[0].replace("[Session ", "")
                    parts = header.split(" · Run ")
                    s_num = int(parts[0])
                    r_num = int(parts[1]) if len(parts) > 1 else 0
                    text = content.split("] ", 1)[1]
                    learnings.append((s_num, r_num, text, row_id))
                except (ValueError, IndexError):
                    learnings.append((0, 0, content, row_id))
            elif content.startswith("[Sim Run "):
                # Legacy format
                try:
                    run_num = int(content.split("]")[0].replace("[Sim Run ", ""))
                    text = content.split("] ", 1)[1]
                    learnings.append((0, run_num, text, row_id))
                except (ValueError, IndexError):
                    learnings.append((0, 0, content, row_id))
            else:
                learnings.append((0, 0, content, row_id))
    except Exception:
        pass

    # Recent run history (for hill-climbing context)
    run_history: list[dict] = []
    last_config: dict | None = None
    try:
        rows = (
            client.table("rht_backtest_runs")
            .select("*")
            .eq("status", "complete")
            .order("created_at", desc=True)
            .limit(20)
            .execute()
        )
        for row in reversed(rows.data or []):  # oldest first
            run_history.append(row)
        if run_history:
            last_config = run_history[-1].get("strategy_config")
    except Exception:
        pass

    # Current session number = max prior session + 1
    prior_sessions = max((l[0] for l in learnings), default=0)
    current_session = prior_sessions + 1

    return {
        "learnings": learnings,
        "run_history": run_history,
        "last_config": last_config,
        "session_number": current_session,
    }


def clear_learnings(client):
    """Delete all simulator learnings from rht_agent_memory."""
    client.table("rht_agent_memory").delete().eq("agent_name", "simulator").eq("memory_type", "learning").execute()
    console.print("[yellow]All prior simulator learnings cleared.[/yellow]")


# ─── Main simulator loop ───────────────────────────────────────────────────────

def run_simulator(
    num_runs: int = 3,
    speed: float = 20.0,          # days/second (0 = as fast as possible)
    starting_balance: float = 5000.0,
    tickers: list[str] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    strategy: dict | None = None,
    browser: bool = False,
    port: int = 7723,
):
    """
    Run the simulator for num_runs iterations over the 3-year period.
    Each run learns from the last and adapts the strategy config.
    Pass browser=True to launch a live browser UI instead of the Rich terminal UI.
    """
    from backtest.engine import BacktestEngine, DEFAULT_STRATEGY
    from rh_math.strategies import evaluate
    from agents.arbitrator import _compute_risk_label, _should_approve
    from rh_math.models import MarketSnapshot

    tickers = tickers or TICKERS
    if start_date is None:
        start_date = date(2021, 1, 1)
    if end_date is None:
        end_date = date(2023, 12, 31)

    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    engine = BacktestEngine(client)

    # ── Load prior learnings + config from DB ───────────────────────────────
    prior = _load_prior_state(client)
    current_config = {**DEFAULT_STRATEGY, **(prior["last_config"] or {}), **(strategy or {})}
    run_history: list[dict] = prior["run_history"]
    # all_learnings: list of (session, run, text, db_id) tuples
    all_learnings: list[tuple] = prior["learnings"]
    session_number: int = prior["session_number"]
    balance = starting_balance  # caller sets this; does not carry over automatically

    if prior["learnings"]:
        console.print(
            f"[dim]Loaded {len(prior['learnings'])} prior learnings and "
            f"{len(prior['run_history'])} prior runs from DB.[/dim]"
        )

    # ── Browser UI setup ────────────────────────────────────────────────────
    if browser:
        from backtest import ui as bui

        def _do_delete_learning(db_id: str):
            try:
                client.table("rht_agent_memory").delete().eq("id", db_id).execute()
            except Exception:
                pass

        actual_port = bui.start(port)
        bui.set_delete_callback(_do_delete_learning)
        console.print(f"\n[bold cyan]Browser UI:[/bold cyan] http://localhost:{actual_port}/")
        console.print("[dim]Opening browser… (keep this terminal running)[/dim]\n")
        time.sleep(0.4)
        bui.open_browser(actual_port)
        time.sleep(0.8)  # give browser time to connect before first events

    def push(payload: dict):
        if browser:
            from backtest import ui as bui
            bui.push_event(payload)

    # Replay prior learnings into browser UI so the feed is populated on load
    if browser and all_learnings:
        for entry in all_learnings:
            s, r, text, db_id = entry
            push({"type": "learning", "text": text, "session_number": s, "run_number": r, "db_id": db_id})

    sim_state = {
        "run_number": 1,
        "total_runs": num_runs,
        "session_number": session_number,
        "current_day": "—",
        "status": "Starting...",
        "balance": balance,
        "start_balance": starting_balance,
        "balance_history": [balance],
        "strategy_config": current_config,
        "run_history": run_history,
        "all_learnings": list(all_learnings),  # seed feed with prior learnings from DB
    }

    with Live(_render_sim(sim_state), refresh_per_second=10, screen=not browser) as live:

        for run_idx in range(num_runs):
            run_number = run_idx + 1
            balance = starting_balance  # each run is independent — reset to starting balance
            sim_state["run_number"] = run_number
            sim_state["strategy_config"] = current_config
            sim_state["status"] = f"Creating run {run_number}..."
            live.update(_render_sim(sim_state))

            run_name = f"Sim Run {run_number} — {start_date} → {end_date}"

            # Pre-load all OHLCV + sentiment into memory for this run (eliminates per-day DB queries)
            sim_state["status"] = f"Run {run_number}: loading market data into memory…"
            live.update(_render_sim(sim_state))
            engine.warm_cache(tickers, start_date, end_date)

            run_id = engine._create_run(
                run_name, "", tickers, start_date, end_date, balance, current_config
            )
            engine._mark_status(run_id, "running")

            # ── Instrumented replay with speed control ──────────────────
            trading_days = engine._get_trading_days(tickers, start_date, end_date)
            if not trading_days:
                sim_state["status"] = f"[red]No data for {start_date}→{end_date}. Seed first.[/red]"
                live.update(_render_sim(sim_state))
                break

            push({
                "type": "run_start",
                "run_number": run_number,
                "total_runs": num_runs,
                "total_days": len(trading_days),
                "config": current_config,
                "start_balance": balance,
            })

            sim_state["balance_history"] = [balance]
            positions: dict[str, dict] = {}
            peak_balance = balance
            total_trades = approved = blocked = 0
            pnl_list: list[float] = []

            delay = 1.0 / speed if speed > 0 else 0.0
            min_hold_days = int(current_config.get("min_hold_days", 0))

            for i, today in enumerate(trading_days):
                # Mark-to-market balance for display (cash + unrealised value of positions)
                mtm_balance = balance
                for tk, pos in positions.items():
                    row = engine._get_historical_row(tk, today)
                    if row:
                        mtm_balance += float(row["close"]) * pos["shares"]

                sim_state["current_day"] = today.isoformat()
                sim_state["status"] = (
                    f"Day {i+1}/{len(trading_days)}  "
                    f"{'▶' if speed > 0 else '⚡'} {speed:.0f}d/s  "
                    f"positions: {len(positions)}"
                )
                sim_state["balance"] = mtm_balance
                sim_state["balance_history"] = sim_state["balance_history"][-300:] + [mtm_balance]
                live.update(_render_sim(sim_state))

                # Build positions payload with today's close price for live P&L
                positions_payload = {}
                for tk, pos in positions.items():
                    row = engine._get_historical_row(tk, today)
                    cur_price = float(row["close"]) if row else pos["cost_basis"]
                    positions_payload[tk] = {
                        "hold_days": (today - pos["open_date"]).days,
                        "entry_price": pos["cost_basis"],
                        "current_price": cur_price,
                        "shares": pos["shares"],
                    }
                push({
                    "type": "day",
                    "date": today.isoformat(),
                    "balance": mtm_balance,
                    "start_balance": starting_balance,
                    "approved": approved,
                    "blocked": blocked,
                    "positions": positions_payload,
                })

                # Drawdown check on mark-to-market value
                if mtm_balance < peak_balance:
                    dd = (peak_balance - mtm_balance) / peak_balance * 100
                    if dd > current_config["risk_max_drawdown_pct"]:
                        sim_state["status"] = f"[red]Drawdown {dd:.1f}% — halting run[/red]"
                        live.update(_render_sim(sim_state))
                        break
                peak_balance = max(peak_balance, mtm_balance)

                all_snaps = {t: engine._build_snapshots(t, today) for t in tickers}

                for ticker in tickers:
                    snaps = all_snaps.get(ticker, [])
                    if not snaps:
                        continue
                    bundle = evaluate(ticker, snaps, all_snaps)
                    if not bundle.verdicts:
                        continue
                    action = engine._decide_action(bundle, current_config)
                    if action is None:
                        continue
                    sharpe = engine._extract_sharpe(bundle)
                    if sharpe is None:
                        continue
                    beta = engine._extract_beta(bundle)

                    position_pct = current_config["risk_max_per_trade_pct"] / 100
                    label = _compute_risk_label(
                        beta=max(beta, 0.5),
                        position_size_pct=position_pct,
                        vol_ceiling=current_config["risk_vol_ceiling"],
                        sharpe=sharpe,
                        min_sharpe=current_config["risk_min_sharpe"],
                    )
                    approved_trade = _should_approve(label, current_config["risk_min_label"]) and label != "BLOCKED"

                    today_row = engine._get_historical_row(ticker, today)
                    if not today_row:
                        continue
                    price = float(today_row["close"])

                    if approved_trade:
                        approved += 1
                        if action == "BUY" and ticker not in positions:
                            shares = round(balance * position_pct / price, 4) if price > 0 else 0
                            cost = shares * price
                            if shares <= 0 or cost > balance:
                                continue
                            total_trades += 1
                            dominant = next(
                                (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                                bundle.verdicts[0],
                            )
                            insert_result = client.table("rht_backtest_trades").insert({
                                "run_id": run_id,
                                "ticker": ticker,
                                "date": today.isoformat(),
                                "action": "BUY",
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
                                "status": "approved",
                                "rationale": dominant.rationale,
                            }).execute()
                            balance -= cost
                            trade_id = insert_result.data[0]["id"] if insert_result.data else None
                            positions[ticker] = {
                                "shares": shares,
                                "cost_basis": price,
                                "trade_id": trade_id,
                                "open_date": today,
                            }
                            push({"type": "trade", "action": "BUY", "ticker": ticker,
                                  "shares": shares, "price": price, "date": today.isoformat()})
                        elif action == "SELL" and ticker in positions:
                            pos = positions[ticker]
                            hold_days = (today - pos["open_date"]).days
                            # Enforce minimum hold gate
                            if hold_days < min_hold_days:
                                total_trades += 1
                                blocked += 1
                                continue
                            pnl = (price - pos["cost_basis"]) * pos["shares"]
                            balance += price * pos["shares"]
                            pnl_list.append(pnl)
                            tax_treatment = "long_term" if hold_days >= 365 else "short_term"
                            total_trades += 1
                            dominant = next(
                                (v for v in bundle.verdicts if v.strategy == bundle.dominant_strategy),
                                bundle.verdicts[0],
                            )
                            client.table("rht_backtest_trades").insert({
                                "run_id": run_id,
                                "ticker": ticker,
                                "date": today.isoformat(),
                                "action": "SELL",
                                "shares": pos["shares"],
                                "price": price,
                                "pnl": round(pnl, 2),
                                "hold_days": hold_days,
                                "tax_treatment": tax_treatment,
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
                                "status": "approved",
                                "rationale": dominant.rationale,
                            }).execute()
                            if pos.get("trade_id"):
                                client.table("rht_backtest_trades").update({
                                    "pnl": round(pnl, 2),
                                    "hold_days": hold_days,
                                    "tax_treatment": tax_treatment,
                                }).eq("id", pos["trade_id"]).execute()
                            push({"type": "trade", "action": "SELL", "ticker": ticker,
                                  "shares": pos["shares"], "price": price, "pnl": round(pnl, 2),
                                  "hold_days": hold_days, "tax_treatment": tax_treatment,
                                  "date": today.isoformat()})
                            del positions[ticker]
                    else:
                        total_trades += 1
                        blocked += 1

                if delay > 0:
                    time.sleep(delay)

            # Close remaining positions at end of run
            if trading_days:
                last_day = trading_days[-1]
                balance, final_pnl = engine._close_positions(
                    run_id, positions, tickers, last_day, last_day, balance, current_config
                )
                pnl_list.extend(final_pnl)

            # Finalize
            wins = [p for p in pnl_list if p > 0]
            total_return_pct = (balance - starting_balance) / starting_balance * 100
            max_dd = engine._compute_max_drawdown(run_id)
            stats = {
                "final_balance": balance,
                "total_return_pct": total_return_pct,
                "win_rate_pct": (len(wins) / len(pnl_list) * 100) if pnl_list else 0.0,
                "max_drawdown_pct": max_dd,
                "total_trades": total_trades,
                "approved_trades": approved,
                "blocked_trades": blocked,
            }
            engine._finalize_run(run_id, stats)
            engine._mark_status(run_id, "complete")

            # Fetch full run record (includes description with tax breakdown)
            run_record = client.table("rht_backtest_runs").select("*").eq("id", run_id).limit(1).execute()
            run_data = run_record.data[0] if run_record.data else {}
            run_data["strategy_config"] = current_config
            # Attach the balance history so shape-distance comparison can use it
            run_data["balance_history"] = sim_state.get("balance_history", [])
            run_history.append(run_data)

            # Extract learnings
            prev_stats = run_history[-2] if len(run_history) >= 2 else None
            learnings = extract_learnings(client, run_id, run_data, prev_stats)

            push({"type": "run_complete", "run": run_data})

            # Persist learnings to DB + feed
            for learning in learnings:
                db_id = None
                try:
                    res = client.table("rht_agent_memory").insert({
                        "agent_name": "simulator",
                        "memory_type": "learning",
                        "content": f"[Session {session_number} · Run {run_number}] {learning}",
                        "session_id": None,
                        "tags": ["simulator", "strategy_learning"],
                    }).execute()
                    db_id = res.data[0]["id"] if res.data else None
                except Exception:
                    pass
                all_learnings.append((session_number, run_number, learning, db_id))
                push({"type": "learning", "text": learning,
                      "session_number": session_number, "run_number": run_number, "db_id": db_id})

            sim_state["run_history"] = run_history
            sim_state["all_learnings"] = all_learnings
            sim_state["balance"] = balance
            sim_state["balance_history"] = sim_state["balance_history"][-300:] + [balance]
            sim_state["status"] = (
                f"Run {run_number} done — {total_return_pct:+.2f}% | "
                f"${balance:,.2f} | Goal: {balance/TARGET_BALANCE*100:.1f}%"
            )
            live.update(_render_sim(sim_state))

            # Check goal
            if balance >= TARGET_BALANCE:
                sim_state["status"] = "[bold green]🎯 $1M GOAL REACHED![/bold green]"
                live.update(_render_sim(sim_state))
                break

            # Adapt strategy for next run
            if run_idx < num_runs - 1:
                current_config = adapt_strategy(current_config, learnings, run_history)
                sim_state["strategy_config"] = current_config
                sim_state["status"] = f"Adapting strategy for run {run_number + 1}..."
                live.update(_render_sim(sim_state))
                push({"type": "config_update", "config": current_config})
                time.sleep(1.5)

        # Final summary
        sim_state["status"] = f"[bold green]Simulation complete — {num_runs} runs[/bold green]"
        live.update(_render_sim(sim_state))
        push({"type": "done"})
        time.sleep(3)

    # Print summary outside Live context
    session_runs = [r for r in run_history if r.get("balance_history")]
    console.print("\n[bold cyan]═══ Simulation Summary ═══[/bold cyan]")
    best = max(run_history, key=lambda r: r.get("total_return_pct", 0)) if run_history else {}
    console.print(f"  Best run: {best.get('total_return_pct', 0):+.2f}% | "
                  f"${best.get('final_balance', 0):,.2f}")
    console.print(f"  Final balance after {num_runs} runs: ${balance:,.2f}")
    console.print(f"  Goal progress: {balance/TARGET_BALANCE*100:.2f}% of $1M")
    console.print(f"\n  [dim]All {num_runs} run IDs stored in rht_backtest_runs[/dim]")

    # ── Post-run shape comparison ──────────────────────────────────────────
    if len(session_runs) >= 2:
        shape = compare_run_shapes(session_runs)
        console.print("\n[bold cyan]═══ Equity Curve Shape Analysis ═══[/bold cyan]")
        mean_d = shape["mean_distance"]
        if mean_d < 0.04:
            diagnosis = "[red]STUCK[/red] — curves nearly identical, strategy not exploring"
        elif mean_d < 0.10:
            diagnosis = "[yellow]LOW VARIANCE[/yellow] — minor shape differences, needs more exploration"
        elif mean_d < 0.20:
            diagnosis = "[green]HEALTHY[/green] — meaningful shape variation between runs"
        else:
            diagnosis = "[bold green]HIGH VARIANCE[/bold green] — strong exploration, diverse strategies"
        console.print(f"  Mean pairwise curve distance: [bold]{mean_d:.4f}[/bold]  {diagnosis}")
        console.print(f"  Min distance (most similar pair): {shape['min_distance']:.4f}")
        console.print(f"  Max distance (most divergent pair): {shape['max_distance']:.4f}")

        # Identify which params changed the most across runs
        if len(session_runs) >= 2:
            import numpy as np
            param_variance = {}
            for key in PARAM_BOUNDS:
                vals = [r.get("strategy_config", {}).get(key) for r in session_runs if r.get("strategy_config", {}).get(key) is not None]
                if vals:
                    param_variance[key] = round(float(np.std(vals)), 4)
            sorted_params = sorted(param_variance.items(), key=lambda x: x[1], reverse=True)
            console.print("\n  [dim]Parameter variance across runs (higher = more exploration):[/dim]")
            for k, v in sorted_params:
                bar = "█" * min(20, int(v * 100))
                console.print(f"    {k:<30} σ={v:.4f}  {bar}")

        push({"type": "shape_analysis", "shape": shape, "diagnosis": diagnosis.replace("[red]","").replace("[/red]","").replace("[yellow]","").replace("[/yellow]","").replace("[green]","").replace("[/green]","").replace("[bold green]","").replace("[bold]","").replace("[/bold]","")})

    if all_learnings:
        console.print("\n[bold cyan]═══ Key Learnings ═══[/bold cyan]")
        for entry in all_learnings[-10:]:
            s, r, text = entry[0], entry[1], entry[2]
            console.print(f"  [cyan][S{s}·R{r}][/cyan] {text}")

    return run_history


# ─── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Multi-run adaptive simulator — learns across runs, targets $1M",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  uv run python -m backtest.simulator
  uv run python -m backtest.simulator --runs 5 --speed 30
  uv run python -m backtest.simulator --speed 1   # 1 day/sec, very visual
  uv run python -m backtest.simulator --speed 0   # as fast as possible
  uv run python -m backtest.simulator --seed --start 2020-01-01 --end 2022-12-31

Speed guide:
  --speed 1    very slow (1 trading day per second) — watch every decision
  --speed 10   moderate — good balance of visibility and pace
  --speed 30   fast — each year takes ~8 seconds
  --speed 0    unlimited — completes in ~20-40s per run
        """,
    )
    parser.add_argument("--runs", type=int, default=3, help="Number of simulation runs (default 3)")
    parser.add_argument("--speed", type=float, default=0.0,
                        help="Days per second (default 0=unlimited, use e.g. --speed 10 to slow down)")
    parser.add_argument("--balance", type=float, default=5000.0, help="Starting balance per run")
    parser.add_argument("--tickers", nargs="+", default=None,
                        help="Override ticker list (default: full Russell 1000 universe)")
    parser.add_argument("--sp500", action="store_true",
                        help="(Deprecated — Russell 1000 is now the default)")
    parser.add_argument("--start", default="2021-01-01", help="Start date YYYY-MM-DD")
    parser.add_argument("--end", default="2023-12-31", help="End date YYYY-MM-DD")
    parser.add_argument("--seed", action="store_true", help="Seed historical data first")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing seed data")
    parser.add_argument("--browser", action="store_true",
                        help="Launch live browser UI instead of terminal Rich display")
    parser.add_argument("--port", type=int, default=7723, help="Port for browser UI server (default 7723)")
    parser.add_argument("--clear-learnings", action="store_true",
                        help="Wipe all accumulated simulator learnings from the DB before running")
    args = parser.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)

    if args.tickers:
        chosen_tickers = args.tickers
    elif args.sp500:
        chosen_tickers = SP500_TICKERS
    else:
        chosen_tickers = SP500_TICKERS  # Russell 1000 is the default universe
    console.print(f"[bold cyan]Ticker universe:[/bold cyan] {len(chosen_tickers)} tickers")

    if args.clear_learnings:
        _client = create_client(
            os.environ["SUPABASE_URL"],
            os.environ["SUPABASE_SERVICE_KEY"],
        )
        clear_learnings(_client)

    if args.seed:
        console.print(f"\n[bold cyan]Seeding historical data[/bold cyan]  {args.start} → {args.end}")
        from backtest.seeder import seed_historical
        from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn, TimeRemainingColumn

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(), TaskProgressColumn(), TimeRemainingColumn(),
            console=console,
        ) as prog:
            task_map = {t: prog.add_task(f"[cyan]{t}", total=None) for t in args.tickers}

            def seed_cb(ticker, done, total):
                prog.update(task_map[ticker], completed=done, total=total)

            seed_historical(
                tickers=chosen_tickers, start=start, end=end,
                overwrite=args.overwrite, progress_callback=seed_cb,
            )
        console.print("[green]Seeding complete.[/green]\n")

    run_simulator(
        num_runs=args.runs,
        speed=args.speed,
        starting_balance=args.balance,
        tickers=chosen_tickers,
        start_date=start,
        end_date=end,
        browser=args.browser,
        port=args.port,
    )
