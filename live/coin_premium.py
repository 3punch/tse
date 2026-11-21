"""Pure simulator for M10: Emami coin premium mean-reversion vs gold.

No model is fitted here. The z-score uses an expanding mean/std of the
premium computed from strictly earlier rows only.
"""

from __future__ import annotations

import math

import pandas as pd

FINE_GOLD_G = 7.3197
GRAMS_PER_OZ = 31.1035
WARMUP = 250
HOLD = 10
THRESHOLD = 1.0


def simulate(df: pd.DataFrame, *, coin: str = "coin_emami_irr_close",
             hold: int = HOLD, threshold: float = THRESHOLD,
             cost_rt: float = 0.0125, start: str | None = None) -> dict:
    """Run the pre-registered non-overlapping coin-vs-gold rule."""
    needed = ["timestamp", "usd_irr_close", "gold_ounce_usd_close",
              "gold_24k_irr_close", coin]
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

    intrinsic = (d["gold_ounce_usd_close"] * d["usd_irr_close"]
                 * FINE_GOLD_G / GRAMS_PER_OZ)
    bubble = d[coin] / intrinsic - 1.0
    prior_mean = bubble.expanding().mean().shift(1)
    prior_std = bubble.expanding().std(ddof=0).shift(1)
    z = (bubble - prior_mean) / prior_std

    if start is not None:
        tz = d["timestamp"].dt.tz
        start_ts = pd.Timestamp(start, tz=tz) if tz is not None else pd.Timestamp(start)
        first = max(WARMUP, int(d.index[d["timestamp"] >= start_ts][0]))
    else:
        first = WARMUP

    decision_idx = list(range(first, len(d) - hold, hold))
    if not decision_idx:
        raise ValueError("no decision blocks in the requested window")

    ratio = 1.0
    prev_asset = "gold"                         # default before the first trade
    switches = 0
    peak = 1.0
    mdd = 0.0
    for t in decision_idx:
        zt = float(z.iloc[t]) if math.isfinite(float(z.iloc[t])) else 0.0
        asset = "coin" if zt < -threshold else "gold"
        p0 = float(d[coin].iloc[t]) if asset == "coin" else float(
            d["gold_24k_irr_close"].iloc[t])
        p1 = float(d[coin].iloc[t + hold]) if asset == "coin" else float(
            d["gold_24k_irr_close"].iloc[t + hold])
        g0 = float(d["gold_24k_irr_close"].iloc[t])
        g1 = float(d["gold_24k_irr_close"].iloc[t + hold])
        if p0 <= 0 or g0 <= 0 or g1 <= 0:
            continue
        asset_ret = p1 / p0 - 1.0
        gold_ret = g1 / g0 - 1.0
        ratio *= (1 + asset_ret) / (1 + gold_ret)
        if asset != prev_asset:
            switches += 1
            ratio *= (1 - cost_rt / 2)
        prev_asset = asset
        peak = max(peak, ratio)
        mdd = min(mdd, ratio / peak - 1)

    elapsed = decision_idx[-1] + hold - decision_idx[0]
    cagr = ratio ** (240.0 / elapsed) - 1 if ratio > 0 else -1.0
    return {
        "ok": True,
        "coin": coin,
        "dropped_rows": dropped,
        "decisions": len(decision_idx),
        "evaluated_sessions": elapsed,
        "start": str(d["timestamp"].iloc[decision_idx[0]].date()),
        "end": str(d["timestamp"].iloc[decision_idx[-1] + hold].date()),
        "terminal_gold_wealth": round(ratio, 6),
        "cagr_vs_gold": round(float(cagr), 6),
        "max_drawdown": round(float(mdd), 6),
        "switches": switches,
        "switches_per_year": round(switches * 240.0 / elapsed, 3),
        "status": "research",
        "verdict": "UNVALIDATED",
    }
