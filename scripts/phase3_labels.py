"""PHASE 3 — triple-barrier labels vs gold.

For each (t, symbol): over the next 5 sessions, does the gold-relative return
touch +4% before -2%?
    1  = +4% first (a winnable long)
    0  = -2% first
    NaN = neither touched -> neutral, dropped from training

Tradability filter ("با در نظر گرفتن صف و حجم مبنا"): a sample is dropped when
the entry session is locked at the upper limit (you could not buy) or the
stock did not trade.  Barriers are evaluated on adjusted-free raw closes but
relative to gold, so corporate-action gaps are the only distortion; the M0
fixes (band 5%, VWAP reference, reopening adjustment) are already in the
feature file's ret_vs_gold.

Output: data/processed/labels.parquet
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(".")
FEAT = ROOT / "data" / "processed" / "features_stage1.parquet"
OUT = ROOT / "data" / "processed" / "labels.parquet"

H = 5          # horizon in sessions
UP = 0.04      # +4%
DN = -0.02     # -2%


def main() -> None:
    f = pd.read_parquet(FEAT)
    f = f.sort_values(["symbol", "session_date"]).reset_index(drop=True)
    out = []
    for sym, g in f.groupby("symbol", sort=True):
        g = g.reset_index(drop=True)
        # cumulative gold-relative log return path over the next H sessions
        r = g["ret_vs_gold"].to_numpy()
        n = len(g)
        first_up = np.full(n, np.inf)
        first_dn = np.full(n, np.inf)
        cum = np.zeros(n)
        for k in range(1, H + 1):
            cum = cum + np.roll(r, -k)
            cum[np.arange(n) >= n - k] = np.nan
            up_hit = (cum >= UP) & np.isinf(first_up)
            dn_hit = (cum <= DN) & np.isinf(first_dn)
            first_up[up_hit] = k
            first_dn[dn_hit] = k
        label = np.where(np.isinf(first_up) & np.isinf(first_dn), np.nan,
                         np.where(first_up < first_dn, 1.0, 0.0))
        g["label"] = label
        g["bars_to_up"] = np.where(np.isinf(first_up), np.nan, first_up)
        g["bars_to_dn"] = np.where(np.isinf(first_dn), np.nan, first_dn)
        out.append(g)
    lab = pd.concat(out, ignore_index=True)

    # realised forward return computed directly from the price path
    lab["fwd_ret_vs_gold_5d"] = (
        lab.groupby("symbol")["ret_vs_gold"]
        .transform(lambda s: s.shift(-1).rolling(5, min_periods=5).sum().shift(-4)))

    # tradability: cannot enter a locked-up or non-trading session
    untradable = (lab["is_locked_up"].fillna(0) > 0.5) | lab["ret_1d"].isna()
    lab.loc[untradable, "label"] = np.nan

    keep = ["session_date", "symbol", "label", "bars_to_up", "bars_to_dn",
            "fwd_ret_vs_gold_5d"]
    lab[keep].to_parquet(OUT, index=False)

    vc = lab["label"].value_counts(dropna=False).sort_index()
    print(f"wrote {OUT}: {len(lab):,} rows")
    print("label distribution:")
    for k, v in vc.items():
        print(f"  {k}: {v:,} ({v/len(lab):.1%})")
    print(f"\nbase rate P(win) among resolved: "
          f"{lab['label'].mean():.3f}")
    print(f"dropped as untradable: {int(untradable.sum()):,}")
    print("\nper-year resolved counts:")
    print(lab.assign(y=pd.to_datetime(lab["session_date"]).dt.year)
          .groupby("y")["label"].agg(["count", "mean"]).round(3).to_string())


if __name__ == "__main__":
    main()
