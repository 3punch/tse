"""Monthly 22-asset allocator — the cost-feasible version.

Universe : 20 TSE stocks + gold + USD
Scores   : everything in expected 3-session excess over gold (%)
             stock_i  E = 4.5*p_i - 1.5      (p from the h3 model)
             gold     E = 0                   (the numeraire)
             USD      E = 0.5 * (usd20 - gold20) / 20 * 3 * 100
Weights  : softmax(E / T) over all 22 -> the model decides the percentages
Clock    : rebalance on the first session of each month (24/yr max, cost-feasible)
Cost     : 1.5% x turnover

Output: fund_premium/monthly_allocator.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import m5_engine as eng  # noqa: E402

COST = 0.015


def load():
    panel = eng.build_panel()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    gold = gold[~gold.index.duplicated()].sort_index()
    usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]) \
        .set_index("date")["usd_irr"].sort_index()
    usd = usd[~usd.index.duplicated()].sort_index()
    p = pd.read_parquet("data/processed/oos_proba_h3.parquet")
    p["session_date"] = pd.to_datetime(p["session_date"])
    p["year"] = p["session_date"].dt.year
    p["score"] = eng.walk_forward_isotonic(p)
    return panel, gold, usd, p


def build_returns(panel, gold, usd):
    close = panel.pivot(index="session_date", columns="symbol", values="close").sort_index()
    g = gold.reindex(close.index).ffill()
    u = usd.reindex(close.index).ffill()
    rets = close.pct_change()
    rets["GOLD"] = g.pct_change()
    rets["USD"] = u.pct_change()
    return rets.fillna(0.0)


def run(rets, p, temp=0.01, cost_mult=1.0, freq="M"):
    idx = list(rets.index)
    # scores at each session
    E = p.pivot(index="session_date", columns="symbol", values="score").reindex(idx)
    E = 4.5 * E - 1.5
    E["GOLD"] = 0.0
    lg = np.log(rets["GOLD"] + 1).rolling(20).sum()
    lu = np.log(rets["USD"] + 1).rolling(20).sum()
    E["USD"] = (0.5 * (lu - lg) / 20 * 3 * 100).fillna(0.0)

    period = pd.Series(idx, index=idx).dt.to_period(freq)
    is_rebal = (period != period.shift(1)).to_numpy()

    w_prev = pd.Series(0.0, index=E.columns)
    wealth, rows, turns, n_reb = 1.0, [], [], 0
    for i, d in enumerate(idx):
        if is_rebal[i]:
            e = E.loc[d].dropna()
            if len(e) > 5:
                w = np.exp((e - e.max()) / temp)
                w = w / w.sum()
                w = w.reindex(E.columns).fillna(0.0)
                turn = float((w - w_prev).abs().sum())
                wealth *= (1 - COST * cost_mult * turn)
                w_prev = w
                turns.append(turn)
                n_reb += 1
        wealth *= (1 + float((w_prev * rets.loc[d]).sum()))
        rows.append({"date": d, "wealth": wealth})
    eq = pd.DataFrame(rows).set_index("date")
    yrs = len(eq) / 240
    g_w = (1 + rets["GOLD"]).cumprod()
    cagr = eq.wealth.iloc[-1] ** (1 / yrs) - 1
    gcagr = g_w.iloc[-1] ** (1 / yrs) - 1
    dd = (eq.wealth / eq.wealth.cummax() - 1).min()
    return eq, {"cagr": cagr, "gold": gcagr, "excess": cagr - gcagr,
                "maxdd": dd, "rebalances": n_reb,
                "avg_turnover": float(np.mean(turns)) if turns else 0.0,
                "terminal": eq.wealth.iloc[-1], "gold_terminal": g_w.iloc[-1]}


def main() -> None:
    panel, gold, usd, p = load()
    rets = build_returns(panel, gold, usd)
    print(f"{len(rets)} sessions, {rets.shape[1]} assets\n")

    print(f"{'freq':>5s}{'temp':>7s}{'cost':>6s}{'CAGR':>9s}{'gold':>9s}"
          f"{'excess':>9s}{'MaxDD':>8s}{'rebal':>7s}{'turn':>7s}")
    best = None
    for freq in ("M", "Q"):
        for temp in (0.005, 0.01, 0.02, 0.05):
            for cm in (1.0, 1.5):
                eq, m = run(rets, p, temp=temp, cost_mult=cm, freq=freq)
                print(f"{freq:>5s}{temp:>7.3f}{cm:>6.1f}{m['cagr']:>9.1%}{m['gold']:>9.1%}"
                      f"{m['excess']:>9.1%}{m['maxdd']:>8.1%}{m['rebalances']:>7d}"
                      f"{m['avg_turnover']:>7.0%}")
                if best is None or m["excess"] > best[1]["excess"]:
                    best = ((freq, temp, cm), m, eq)
    (freq, temp, cm), m, eq = best
    print(f"\nbest: freq={freq} temp={temp} cost x{cm}")
    print(f"  terminal {m['terminal']:.2f}x vs gold {m['gold_terminal']:.2f}x")
    eq.to_csv("fund_premium/monthly_allocator.csv")
    yr = eq.groupby(eq.index.year)["wealth"].agg(["first", "last"])
    yr["ret"] = (yr["last"] / yr["first"] - 1) * 100
    g = (1 + rets["GOLD"]).cumprod()
    gy = g.groupby(g.index.year).agg(["first", "last"])
    gy["ret"] = (gy["last"] / gy["first"] - 1) * 100
    print("\n  by year:")
    for y in yr.index:
        if y in gy.index:
            print(f"    {y}: {yr.loc[y,'ret']:+7.1f}% vs gold {gy.loc[y,'ret']:+7.1f}%"
                  f"  -> {yr.loc[y,'ret']-gy.loc[y,'ret']:+6.1f} pp")


if __name__ == "__main__":
    main()
