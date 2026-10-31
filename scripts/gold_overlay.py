"""Gold-overlay test — gold is the base, stocks are a capped satellite.

Three rules, all weekly (every 5 sessions) to cap turnover:

  gold_baseline  100% gold, no trades
  selective      100% gold; if max proba > 0.55, put 30% in the Top-1 name for
                 the next 5 sessions, else stay 100% gold
  weighted       w_i = clip((p_i - 0.5) * 2, 0, 0.30) for the Top-3, rest gold,
                 rebalanced weekly (no 0.60 gate — proven to hurt)

All P&L is computed in GOLD UNITS: a stock sleeve of weight w contributes
w x [(1+r_stock)/(1+r_gold) - 1], so a 100% gold book is exactly 1.0 by
construction. Costs are 1.3% per leg on the traded weight (2.6% round trip).

Usage: python scripts/gold_overlay.py
"""
from __future__ import annotations

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

NET_COST = float(os.environ.get("COST_LEG", 0.013))  # 1.3% per leg = 2.6% round trip
COST_LEG = NET_COST
TOP_N = 3
SLEEVE = 0.30
PROBA_MIN = 0.55
WEEK = int(os.environ.get("WEEK", 5))
TDY = 240.0


def load():
    f = pd.read_parquet("data/processed/features_stage1.parquet")
    p = pd.read_parquet("data/processed/oos_proba_A2.parquet")
    f["session_date"] = pd.to_datetime(f["session_date"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    d = f.merge(p[["session_date", "symbol", "proba"]], on=["session_date", "symbol"])
    close = d.pivot(index="session_date", columns="symbol", values="close").sort_index()
    proba = d.pivot(index="session_date", columns="symbol", values="proba").sort_index()
    locked = d.pivot(index="session_date", columns="symbol",
                     values="is_locked_up").sort_index().fillna(0)
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    first = proba.dropna(how="all").index[0]
    return close.loc[first:], proba.loc[first:], locked.loc[first:], gold


def gold_relative_returns(close: pd.DataFrame, gold: pd.Series) -> tuple[pd.DataFrame, pd.Series]:
    g = gold.reindex(pd.DatetimeIndex(close.index)).ffill()
    r_gold = g.pct_change().fillna(0.0)
    r_stock = close.pct_change()
    rel = (1.0 + r_stock).div(1.0 + r_gold, axis=0) - 1.0
    return rel, g


def run(close, proba, locked, gold, mode: str) -> tuple[pd.DataFrame, dict]:
    rel, g = gold_relative_returns(close, gold)
    dates = list(close.index)
    w = pd.Series(0.0, index=close.columns)
    wealth, rows = 1.0, []
    trades, cost_tot, turn_tot = 0, 0.0, 0.0

    for i, d in enumerate(dates):
        cost = 0.0
        if i % WEEK == 0 and d in proba.index and i > 0:
            pr = proba.loc[d].dropna().sort_values(ascending=False)
            tgt = pd.Series(0.0, index=close.columns)
            if mode == "selective":
                if len(pr) and pr.iloc[0] > PROBA_MIN:
                    name = pr.index[0]
                    if locked.loc[d, name] < 0.5:
                        tgt[name] = SLEEVE
            elif mode == "weighted":
                for name, p in pr.head(TOP_N).items():
                    if locked.loc[d, name] >= 0.5:
                        continue
                    tgt[name] = float(np.clip((p - 0.5) * 2.0, 0.0, SLEEVE))
            dw = float((tgt - w).abs().sum())
            if dw > 1e-9:
                cost = dw * COST_LEG
                turn_tot += dw / 2.0
                w = tgt
                trades += 1
        r = float((w * rel.loc[d].fillna(0.0)).sum()) if i else 0.0
        wealth *= (1.0 + r - cost)
        cost_tot += cost
        rows.append({"date": d, "wealth_gold": wealth, "cost": cost,
                     "stock_weight": float(w.sum()), "n_names": int((w > 0).sum())})

    eq = pd.DataFrame(rows)
    yrs = len(eq) / TDY
    g_ratio = float(g.iloc[-1] / g.iloc[0])
    rel_r = eq["wealth_gold"].pct_change().dropna()
    m = {
        "strategy": mode,
        "CAGR_absolute": float((eq["wealth_gold"].iloc[-1] * g_ratio) ** (1 / yrs) - 1),
        "CAGR_gold_benchmark": float(g_ratio ** (1 / yrs) - 1),
        "CAGR_vs_gold": float(eq["wealth_gold"].iloc[-1] ** (1 / yrs) - 1),
        "Sharpe_gold": float(rel_r.mean() / rel_r.std(ddof=1) * np.sqrt(TDY))
        if rel_r.std(ddof=1) > 0 else 0.0,
        "MaxDD_gold": float((eq["wealth_gold"] / eq["wealth_gold"].cummax() - 1).min()),
        "trades": trades,
        "turnover_per_year": float(turn_tot / yrs),
        "cost_drag_total_pct": float(cost_tot * 100),
        "cost_drag_per_year_pct": float(cost_tot / yrs * 100),
        "terminal_gold_wealth": float(eq["wealth_gold"].iloc[-1]),
        "avg_stock_weight": float(eq["stock_weight"].mean()),
        "days_in_market_pct": float((eq["stock_weight"] > 0).mean() * 100),
    }
    return eq, m


def main() -> None:
    close, proba, locked, gold = load()
    print(f"{len(close)} sessions, {close.index[0].date()} .. {close.index[-1].date()}")

    rows, curves = [], {}
    for cost_tag, c in (("net", NET_COST), ("gross", 0.0)):
        globals()["COST_LEG"] = c
        for mode in ("gold_baseline", "selective", "weighted"):
            eq, m = run(close, proba, locked, gold, mode)
            m["cost_basis"] = cost_tag
            rows.append(m)
            curves[(mode, cost_tag)] = eq
            print(f"{cost_tag:5s} {mode:14s} CAGR_abs={m['CAGR_absolute']:+.1%} "
                  f"vsGold={m['CAGR_vs_gold']:+.1%} Sharpe={m['Sharpe_gold']:+.2f} "
                  f"MaxDD={m['MaxDD_gold']:.1%} trades={m['trades']:3d} "
                  f"cost={m['cost_drag_total_pct']:5.1f}% terminal={m['terminal_gold_wealth']:.4f}")

    out = pd.DataFrame(rows)[["strategy", "cost_basis", "CAGR_absolute",
                              "CAGR_gold_benchmark", "CAGR_vs_gold", "Sharpe_gold",
                              "MaxDD_gold", "trades", "turnover_per_year",
                              "cost_drag_total_pct", "cost_drag_per_year_pct",
                              "terminal_gold_wealth", "avg_stock_weight",
                              "days_in_market_pct"]]
    out.to_csv("reports/gold_overlay_report.csv", index=False)

    fig, ax = plt.subplots(figsize=(10, 5))
    colours = {"gold_baseline": "#666666", "selective": "#1f5fbf", "weighted": "#2e7d32"}
    for mode in ("gold_baseline", "selective", "weighted"):
        eq = curves[(mode, "net")]
        ax.plot(eq["date"], eq["wealth_gold"], lw=1.8, color=colours[mode],
                label=f"{mode} net (terminal {eq['wealth_gold'].iloc[-1]:.3f})")
    ax.plot(curves[("weighted", "gross")]["date"],
            curves[("weighted", "gross")]["wealth_gold"], lw=1.0, ls=":",
            color="#2e7d32", alpha=0.8, label="weighted gross (no costs)")
    ax.axhline(1.0, ls="--", color="#b3261e", lw=1.2, label="hold gold = 1.0")
    ax.set_title("Gold-overlay strategies in gold units (1.0 = hold gold)")
    ax.set_ylabel("terminal gold wealth")
    ax.legend(fontsize=8, loc="lower left")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig("reports/gold_overlay_equity.png", dpi=120)
    print("\nwrote reports/gold_overlay_report.csv, reports/gold_overlay_equity.png")


if __name__ == "__main__":
    main()
