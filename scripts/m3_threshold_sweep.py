"""Threshold sweep for the selective overlay.

The F1-optimal threshold is not the P&L-optimal one: a model that predicts
~0.2 for events that happen 30% of the time maximises F1 by labelling almost
everything positive, which trades every week and picks noise.  This sweeps the
threshold so the report can show both and explain the gap.

Output: reports/m3_threshold_sweep.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import m3_eval as ev  # noqa: E402

GRID = [0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
TAGS = sys.argv[1:] or ["A2", "h10", "h3", "news"]


def main() -> None:
    f, gold = ev.load_features()
    rows = []
    for tag in TAGS:
        if not Path(f"data/processed/oos_proba_{tag}.parquet").exists():
            continue
        for thr in GRID:
            for basis, cost in (("gross", 0.0), ("net", ev.COST_LEG)):
                _, m = ev.run_overlay(f, gold, tag, thr, cost)
                m["cost_basis"] = basis
                rows.append(m)
        sub = pd.DataFrame([r for r in rows if r["tag"] == tag and r["cost_basis"] == "gross"])
        best = sub.loc[sub["CAGR_vs_gold"].idxmax()]
        print(f"{tag:5s} best gross threshold {best['threshold']:.2f} "
              f"-> {best['CAGR_vs_gold']:+.1%}, trades={int(best['trades'])}")
    pd.DataFrame(rows).to_csv("reports/m3_threshold_sweep.csv", index=False)
    print("\nwrote reports/m3_threshold_sweep.csv")


if __name__ == "__main__":
    main()
