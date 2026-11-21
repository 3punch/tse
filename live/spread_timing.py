"""Pure two-asset spread timing simulator for the pre-registered M11 study.

The signal uses only an expanding, strictly-prior z-score of the price ratio.
No model is fitted and no future data is used.
"""

from __future__ import annotations

import math

import pandas as pd

WARMUP = 250
HOLD = 10
THRESHOLD = 1.0


def simulate(df: pd.DataFrame, *, cheap: str, benchmark: str,
             hold: int = HOLD, threshold: float = THRESHOLD,
             cost_rt: float = 0.0125, start: str | None = None) -> dict:
    """Hold `cheap` when its relative price is low, else `benchmark`."""
    needed = ["timestamp", cheap, benchmark]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    if hold < 1 or threshold <= 0 or cost_rt < 0:
        raise ValueError("hold/threshold/cost_rt out of range")

    d = df[needed].copy()
    d["timestamp"] = pd.to_datetime(d["timestamp"])
    d = d.dropna(subset=needed).sort_values("timestamp").reset_index(drop=True)
    dropped = len(df) - len(d)
    if len(d) <= WARMUP + hold + 1:
        raise ValueError("not enough rows after dropping NaNs")

    ratio = d[cheap] / d[benchmark]
    prior_mean = ratio.expanding().mean().shift(1)
    prior_std = ratio.expanding().std(ddof=0).shift(1)
    z = (ratio - prior_mean) / prior_std

    if start is not None:
        tz = d["timestamp"].dt.tz
        start_ts = pd.Timestamp(start, tz=tz) if tz is not None else pd.Timestamp(start)
        first = max(WARMUP, int(d.index[d["timestamp"] >= start_ts][0]))
    else:
        first = WARMUP
    decision_idx = list(range(first, len(d) - hold, hold))
    if not decision_idx:
        raise ValueError("no decision blocks in the requested window")

    wealth_ratio = 1.0
    prev = benchmark
    switches = 0
    peak = 1.0
    mdd = 0.0
    for t in decision_idx:
        zt = float(z.iloc[t])
        asset = cheap if math.isfinite(zt) and zt < -threshold else benchmark
        p0 = float(d[asset].iloc[t])
        p1 = float(d[asset].iloc[t + hold])
        b0 = float(d[benchmark].iloc[t])
        b1 = float(d[benchmark].iloc[t + hold])
        if min(p0, p1, b0, b1) <= 0:
            continue
        wealth_ratio *= (p1 / p0) / (b1 / b0)
        if asset != prev:
            switches += 1
            wealth_ratio *= (1 - cost_rt / 2)
        prev = asset
        peak = max(peak, wealth_ratio)
        mdd = min(mdd, wealth_ratio / peak - 1)

    elapsed = decision_idx[-1] + hold - decision_idx[0]
    cagr = wealth_ratio ** (240.0 / elapsed) - 1 if wealth_ratio > 0 else -1.0
    return {
        "ok": True,
        "cheap": cheap,
        "benchmark": benchmark,
        "dropped_rows": dropped,
        "decisions": len(decision_idx),
        "evaluated_sessions": elapsed,
        "start": str(d["timestamp"].iloc[decision_idx[0]].date()),
        "end": str(d["timestamp"].iloc[decision_idx[-1] + hold].date()),
        "terminal_gold_wealth": round(wealth_ratio, 6),
        "cagr_vs_gold": round(float(cagr), 6),
        "max_drawdown": round(float(mdd), 6),
        "switches": switches,
        "switches_per_year": round(switches * 240.0 / elapsed, 3),
        "status": "research",
        "verdict": "UNVALIDATED",
    }
