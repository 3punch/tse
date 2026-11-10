"""Diagnostics for the regime test — reported in `reports/regime_test.md` §3.

These are NOT part of the pre-registered experiment. They exist to explain why
the pre-registered result is what it is, and they were run after the verdict.

    python scripts/regime_diagnostics.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from regime_test import (build_index, detect_regimes, load_data,  # noqa: E402
                         metrics, per_year, run_arm)

OUT = Path(__file__).resolve().parent.parent / "reports" / "regime_test"


def main() -> None:
    panel, gold = load_data()
    all_s = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    scored = set(panel.dropna(subset=["proba"])["session_date"])
    gold_ok = set(gold.dropna().index)
    ev = pd.DatetimeIndex([d for d in all_s if d in scored and d in gold_ok])

    g = gold.reindex(all_s).ffill()
    idx = build_index(panel, all_s)
    reg = detect_regimes(g, idx)["regime"]
    sub = panel[panel["session_date"].isin(ev)]

    # ---- 3a: cost attribution ----
    rows = []
    for name, filt, cost in [("R0 @1.25%", False, 0.0125),
                             ("R1 @1.25%", True, 0.0125),
                             ("R0 @0", False, 0.0),
                             ("R1 @0", True, 0.0)]:
        eq, tr = run_arm(sub, gold, ev, reg, regime_filter=filt, cost_rt=cost)
        m = metrics(eq, ev, name)
        rows.append({"arm": name, "cagr_vs_gold": m["cagr_vs_gold"],
                     "max_dd": m["max_drawdown"], "trades": len(tr)})
    cost_tbl = pd.DataFrame(rows)
    print("3a — cost attribution")
    print(cost_tbl.to_string(index=False, float_format=lambda x: f"{x:.4f}"))

    # ---- 3b: inverted filter ----
    inv = reg.map({"gold_led": "stock_led", "stock_led": "gold_led", "flat": "flat"})
    eq_i, tr_i = run_arm(sub, gold, ev, inv, regime_filter=True)
    m_i = metrics(eq_i, ev, "R1 inverted")
    print(f"\n3b — inverted filter: CAGR {m_i['cagr_vs_gold']:+.2%}, "
          f"{len(tr_i)} trades")

    # ---- 3c: forward excess by regime ----
    proba = panel.pivot(index="session_date", columns="symbol", values="proba").reindex(all_s)
    close = panel.pivot(index="session_date", columns="symbol", values="close").reindex(all_s)
    H = 3
    g_fwd = g.shift(-H) / g - 1
    s_fwd = close.shift(-H) / close - 1
    rel = (1 + s_fwd).div(1 + g_fwd, axis=0) - 1

    recs = []
    for d in all_s:
        r = proba.loc[d].dropna()
        if r.empty or pd.isna(reg.get(d)):
            continue
        sym = r.idxmax()
        if sym not in rel.columns or pd.isna(rel.loc[d, sym]):
            continue
        recs.append({"date": d, "regime": reg[d], "symbol": sym,
                     "proba": float(r.max()), "fwd_rel": float(rel.loc[d, sym])})
    fwd = pd.DataFrame(recs)
    fwd = fwd[fwd["date"] >= pd.Timestamp("2022-04-18")]

    grp = fwd.groupby("regime")["fwd_rel"]
    tbl = grp.agg(["count", "mean", "median", "std"]).assign(
        t_stat=lambda x: x["mean"] / (x["std"] / np.sqrt(x["count"])),
        pct_positive=lambda x: grp.apply(lambda s: (s > 0).mean()))
    print("\n3c — top-1 forward 3-session excess vs gold, by regime")
    print(tbl.to_string(float_format=lambda x: f"{x:+.4f}"))

    OUT.mkdir(parents=True, exist_ok=True)
    cost_tbl.to_csv(OUT / "diag_cost.csv", index=False)
    pd.DataFrame([{"arm": "R1 inverted", **m_i}]).to_csv(OUT / "diag_inverted.csv", index=False)
    tbl.to_csv(OUT / "diag_by_regime.csv")
    fwd.to_csv(OUT / "diag_observations.csv", index=False)
    print(f"\nwrote {OUT}/diag_*.csv")


if __name__ == "__main__":
    main()
