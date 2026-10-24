"""Monthly P&L for every strategy tested.

Two numbers per month, because they answer different questions:
  * absolute  — rial return of the book (what the account statement shows)
  * vs gold   — return in gold units (the actual mandate)

Gold is the numeraire, so "vs gold" is the strategy's monthly return minus
gold's monthly return, compounded.

Output: reports/monthly_profit.csv + printed table.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import gold_overlay as go  # noqa: E402
import m3_eval as ev  # noqa: E402

# (label, kind, tag, threshold)
STRATS = [
    ("gold 100%",            "gold",     None, None),
    ("A2 selective 0.55",    "model",    "A2",  0.55),
    ("A2 weighted weekly",   "weighted", "A2",  None),
    ("h10 selective 0.50",   "model",    "h10", 0.50),
    ("h3 selective 0.60",    "model",    "h3",  0.60),
    ("news selective 0.65",  "model",    "news", 0.65),
]


def monthly(eq: pd.DataFrame, gold: pd.Series) -> pd.DataFrame:
    s = eq.set_index(pd.DatetimeIndex(eq["date"]))["wealth_gold"]
    m = s.resample("ME").last()
    m_rel = m.pct_change().dropna()
    g = gold.reindex(m.index).ffill()
    g_ratio = g / g.iloc[0]
    # absolute rial return of the book
    abs_level = m * g_ratio
    m_abs = abs_level.pct_change().dropna()
    return pd.DataFrame({"month": m_rel.index, "rel": m_rel.to_numpy(),
                         "abs": m_abs.to_numpy()})


def main() -> None:
    f, gold = ev.load_features()
    close, proba, locked, gold2 = go.load()

    rows, monthly_all = [], []
    for label, kind, tag, thr in STRATS:
        if kind == "gold":
            eq = pd.DataFrame({"date": close.index,
                               "wealth_gold": np.ones(len(close))})
        elif kind == "weighted":
            go.WEEK, go.COST_LEG = 10, 0.00625
            eq, _ = go.run(close, proba, locked, gold2, "weighted")
        else:
            eq, _ = ev.run_overlay(f, gold, tag, thr, ev.COST_LEG)

        mm = monthly(eq, gold)
        monthly_all.append(mm.assign(strategy=label))
        n_months = len(mm)          # calendar months actually observed
        avg_geo_rel = (eq["wealth_gold"].iloc[-1] ** (1 / n_months)) - 1
        g_ratio = float(gold.reindex(pd.DatetimeIndex(eq["date"])).ffill().iloc[-1]
                        / gold.reindex(pd.DatetimeIndex(eq["date"])).ffill().iloc[0])
        avg_geo_abs = ((eq["wealth_gold"].iloc[-1] * g_ratio) ** (1 / n_months)) - 1
        rows.append({
            "strategy": label,
            "months": len(mm),
            "avg_month_abs": avg_geo_abs,
            "avg_month_rel": avg_geo_rel,
            "median_month_rel": float(mm["rel"].median()),
            "best_month_rel": float(mm["rel"].max()),
            "worst_month_rel": float(mm["rel"].min()),
            "pct_positive_months": float((mm["rel"] > 0).mean()),
            "terminal_gold": float(eq["wealth_gold"].iloc[-1]),
        })

    out = pd.DataFrame(rows)
    out.to_csv("reports/monthly_profit.csv", index=False)
    pd.concat(monthly_all).to_csv("reports/monthly_returns_detail.csv", index=False)

    pd.set_option("display.width", 200)
    show = out.copy()
    for c in ["avg_month_abs", "avg_month_rel", "median_month_rel",
              "best_month_rel", "worst_month_rel", "pct_positive_months"]:
        show[c] = (show[c] * 100).round(2)
    show["terminal_gold"] = show["terminal_gold"].round(3)
    print(show.to_string(index=False))
    print("\nwrote reports/monthly_profit.csv, monthly_returns_detail.csv")

    # gold's own monthly average, for context
    g = gold.reindex(pd.DatetimeIndex(close.index)).ffill()
    gm = g.resample("ME").last().pct_change().dropna()
    print(f"\ngold: avg monthly {((g.iloc[-1]/g.iloc[0])**(1/(len(gm)))-1)*100:.2f}%  "
          f"median {gm.median()*100:.2f}%  positive months {(gm>0).mean():.0%}")


if __name__ == "__main__":
    main()
