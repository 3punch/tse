"""Sensitivity grid for the gold overlay: holding period x cost schedule.

2.6% round trip is the brief's assumption (0.8% fee + 0.5% slippage per leg).
The real TSE schedule is 0.37% buy + 0.88% sell = 1.25% round trip, so both
are run to show how much of the verdict is the cost assumption.

Output: reports/gold_overlay_sensitivity.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import gold_overlay as go  # noqa: E402


def main() -> None:
    close, proba, locked, gold = go.load()
    rows = []
    for cost_tag, cost in (("2.6% round trip (brief)", 0.013),
                           ("1.25% round trip (real TSE)", 0.00625)):
        for week in (5, 10, 20):
            go.WEEK = week
            go.COST_LEG = cost
            for mode in ("selective", "weighted"):
                _, m = go.run(close, proba, locked, gold, mode)
                m["cost_basis"] = cost_tag
                m["rebalance_sessions"] = week
                rows.append(m)
                print(f"{cost_tag:28s} every {week:2d} {mode:10s} "
                      f"vsGold={m['CAGR_vs_gold']:+.1%} Sharpe={m['Sharpe_gold']:+.2f} "
                      f"MaxDD={m['MaxDD_gold']:.1%} trades={m['trades']:3d} "
                      f"cost/yr={m['cost_drag_per_year_pct']:.1f}% "
                      f"terminal={m['terminal_gold_wealth']:.4f}")
    out = pd.DataFrame(rows)[["strategy", "cost_basis", "rebalance_sessions",
                              "CAGR_absolute", "CAGR_vs_gold", "Sharpe_gold",
                              "MaxDD_gold", "trades", "turnover_per_year",
                              "cost_drag_per_year_pct", "terminal_gold_wealth"]]
    out.to_csv("reports/gold_overlay_sensitivity.csv", index=False)
    print("\nwrote reports/gold_overlay_sensitivity.csv")


if __name__ == "__main__":
    main()
