"""Three-way allocator: stocks / gold / USD, all scored as excess over gold.

Design locked in reports/allocator_design.md:
  - exit on score deterioration + a -4% hard stop
  - rotate freely among stocks, gold, USD
  - no maximum holding period
  - switch only when the expected gain clears the switching cost

Everything is measured in "expected 3-session excess over gold", so argmax is
meaningful across asset classes.

Output: fund_premium/allocator_results.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import m5_engine as eng  # noqa: E402

COST = {
    ("stock", "gold"): 0.0150,
    ("gold", "stock"): 0.0150,
    ("stock", "usd"): 0.0200,
    ("usd", "stock"): 0.0200,
    ("gold", "usd"): 0.0100,
    ("usd", "gold"): 0.0100,
}
HARD_STOP = -0.04
KIND = {}


def load():
    panel = eng.build_panel()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    gold = gold[~gold.index.duplicated()].sort_index()
    usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]) \
        .set_index("date")["usd_irr"].sort_index()
    usd = usd[~usd.index.duplicated()].sort_index()
    return panel, gold, usd


def expected_stock(panel, proba):
    """E_i = 4.5*p - 1.5 in percent, from the barrier geometry."""
    return 4.5 * proba - 1.5


def expected_usd(gold, usd, sessions, look=20, damp=0.5):
    lg = np.log(gold.reindex(sessions).ffill())
    lu = np.log(usd.reindex(sessions).ffill())
    mom = (lu.diff(look) - lg.diff(look)) / look * 3.0
    return (mom * damp).rename("E_usd")


def run(panel, gold, usd, proba, cost_mult=1.0, every=1, verbose=False):
    sessions = pd.DatetimeIndex(sorted(panel.session_date.unique()))
    close = panel.pivot(index="session_date", columns="symbol", values="close").sort_index()
    gret = gold.reindex(close.index).ffill().pct_change()
    uret = usd.reindex(close.index).ffill().pct_change()
    sret = close.pct_change()
    e_usd = expected_usd(gold, usd, close.index)

    p = proba.copy()
    p["E"] = expected_stock(panel=None, proba=p["score"])
    e_stock = p.pivot(index="session_date", columns="symbol", values="E").sort_index()

    idx = list(close.index)
    held, kind, entry_ex = None, "gold", 0.0
    wealth, log = 1.0, []
    switches = 0

    for i, d in enumerate(idx):
        if i == 0:
            log.append({"date": d, "wealth": 1.0, "held": "gold", "kind": "gold"})
            continue

        # ---- mark the book ----
        if kind == "stock" and held in sret.columns:
            r = sret.loc[d, held]
            r = 0.0 if pd.isna(r) else r
        elif kind == "usd":
            r = uret.loc[d]
            r = 0.0 if pd.isna(r) else r
        else:
            r = gret.loc[d]
            r = 0.0 if pd.isna(r) else r
        wealth *= (1 + r)

        # track excess vs gold since entry (for the hard stop)
        g_r = gret.loc[d] if pd.notna(gret.loc[d]) else 0.0
        entry_ex = (1 + entry_ex) * (1 + r) / (1 + g_r) - 1

        # ---- decide for tomorrow (only every `every` sessions) ----
        if every > 1 and i % every != 0:
            log.append({"date": d, "wealth": wealth, "held": held or kind, "kind": kind})
            continue
        e_s = e_stock.loc[d].dropna() if d in e_stock.index else pd.Series(dtype=float)
        e_u = e_usd.loc[d] if d in e_usd.index else np.nan
        cand = {"gold": 0.0}
        if len(e_s):
            cand[e_s.idxmax()] = float(e_s.max())
        if pd.notna(e_u):
            cand["__usd__"] = float(e_u)

        cur_key = held if kind == "stock" else ("__usd__" if kind == "usd" else "gold")
        # BUG FIX: the current asset's score must be its OWN score, not -9 when it
        # is not the single best name. Otherwise the cost gate never binds.
        if kind == "stock":
            cur_e = float(e_s.get(held, -9.0))
        elif kind == "usd":
            cur_e = float(e_u) if pd.notna(e_u) else -9.0
        else:
            cur_e = 0.0

        # hard stop: forced exit from a losing stock
        forced = kind == "stock" and entry_ex < HARD_STOP

        best_key = max(cand, key=cand.get)
        best_e = cand[best_key]
        cost = COST.get((kind, "usd" if best_key == "__usd__" else
                         ("gold" if best_key == "gold" else "stock")), 0.0) * cost_mult

        if forced or (best_key != cur_key and best_e - cur_e > cost):
            switches += 1
            wealth *= (1 - cost)
            held = None if best_key in ("gold", "__usd__") else best_key
            kind = "usd" if best_key == "__usd__" else ("gold" if best_key == "gold" else "stock")
            entry_ex = 0.0

        log.append({"date": d, "wealth": wealth, "held": held or kind, "kind": kind})

    eq = pd.DataFrame(log).set_index("date")
    yrs = len(eq) / 240
    cagr = eq.wealth.iloc[-1] ** (1 / yrs) - 1
    gold_w = (1 + gret.fillna(0)).cumprod()
    gcagr = gold_w.iloc[-1] ** (1 / yrs) - 1
    dd = (eq.wealth / eq.wealth.cummax() - 1).min()
    return eq, {"cagr": cagr, "gold_cagr": gcagr, "excess": cagr - gcagr,
                "maxdd": dd, "switches": switches, "sw_per_yr": switches / yrs,
                "terminal": eq.wealth.iloc[-1], "gold_terminal": gold_w.iloc[-1]}


def main() -> None:
    panel, gold, usd = load()
    p = pd.read_parquet("data/processed/oos_proba_h3.parquet")
    p["session_date"] = pd.to_datetime(p["session_date"])
    p["year"] = p["session_date"].dt.year
    p["score"] = eng.walk_forward_isotonic(p)

    print("three-way allocator (stocks / gold / USD), unit = 3-session excess over gold")
    rows = []
    for cm, ev in ((1.0,1),(1.0,3),(1.0,5),(1.5,3),(2.0,3)):
        eq, m = run(panel, gold, usd, p, cost_mult=cm, every=ev)
        m["every"] = ev
        m["cost_mult"] = cm
        rows.append(m)
        print(f"  cost x{cm} every {ev}d: CAGR {m['cagr']:+.1%} | gold {m['gold_cagr']:+.1%} | "
              f"excess {m['excess']:+.1%} | MaxDD {m['maxdd']:.1%} | "
              f"switches {m['switches']} ({m['sw_per_yr']:.1f}/yr)")
        if cm == 1.0 and ev == 3:
            eq.to_csv("fund_premium/allocator_daily.csv")
            yr = eq.groupby(eq.index.year)["wealth"].agg(["first", "last"])
            yr["ret"] = (yr["last"] / yr["first"] - 1) * 100
            g_yr = gold_w = (1 + gold.reindex(eq.index).ffill().pct_change().fillna(0)).cumprod()
            g_yr = g_yr.groupby(g_yr.index.year).agg(["first", "last"])
            g_yr["ret"] = (g_yr["last"] / g_yr["first"] - 1) * 100
            print("\n  by year (strategy vs gold):")
            for y in yr.index:
                if y in g_yr.index:
                    print(f"    {y}: {yr.loc[y,'ret']:+7.1f}% vs {g_yr.loc[y,'ret']:+7.1f}%"
                          f"  -> {yr.loc[y,'ret']-g_yr.loc[y,'ret']:+6.1f} pp")
    pd.DataFrame(rows).to_csv("fund_premium/allocator_results.csv", index=False)


if __name__ == "__main__":
    main()
