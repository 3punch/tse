"""Cost-aware re-test — three allocation rules on the same predictions.

Cost model: 0.8% fee + 0.5% slippage per leg = 1.3% one way, 2.6% round trip.
One-way turnover is |dw|/2, so cost = oneway_turnover x 2.6%.

  baseline      daily re-rank, min hold 5 sessions, proba > 0.50
  filtered      same, but only trade when the best name clears proba > 0.60
  low_turnover  rebalance every 5 sessions only, proba > 0.55

Usage: python scripts/cost_backtests.py A1 [A2 orig]
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import os
COST_LEG = float(os.environ.get("COST_LEG", 0.008 + 0.005))
TOP_N = 3
EQUITY_W = 0.70

VARIANTS = {
    "baseline":     {"min_hold": 5, "proba_min": 0.50, "rebal": 1},
    "filtered":     {"min_hold": 5, "proba_min": 0.60, "rebal": 1},
    "low_turnover": {"min_hold": 0, "proba_min": 0.55, "rebal": 5},
}


def run_one(df: pd.DataFrame, close: pd.DataFrame, proba: pd.DataFrame,
            locked: pd.DataFrame, gold: pd.Series, v: dict) -> tuple[pd.DataFrame, dict]:
    dates = list(close.index)
    held = pd.Series(0.0, index=close.columns)
    equity, rows = 1.0, []
    trades, last_trade, cost_tot, turn_tot = 0, -10**9, 0.0, 0.0
    for i, d in enumerate(dates):
        r = close.pct_change().loc[d].fillna(0.0) if i else pd.Series(0.0, index=close.columns)
        cost = 0.0
        do_rebal = (i % v["rebal"] == 0) and (i - last_trade) >= v["min_hold"]
        if do_rebal and d in proba.index:
            pr = proba.loc[d].dropna()
            pr = pr[pr > v["proba_min"]].sort_values(ascending=False)
            names = [s for s in pr.index[:TOP_N] if locked.loc[d, s] < 0.5]
            tgt = pd.Series(0.0, index=close.columns)
            if names:
                tgt[names] = EQUITY_W / len(names)
            dw = (tgt - held).abs().sum()
            if dw > 1e-9:
                cost = dw * COST_LEG
                turn_tot += dw / 2.0
                held = tgt
                trades += 1
                last_trade = i
        equity *= (1.0 + float((held * r).sum()) - cost)
        cost_tot += cost
        rows.append({"date": d, "equity": equity, "cost": cost,
                     "n_held": int((held > 0).sum())})
    eq = pd.DataFrame(rows)
    g = gold.reindex(pd.DatetimeIndex(eq["date"])).ffill()
    eq["gold"] = g.to_numpy()          # align by position, not by index label
    eq["wealth_gold"] = (eq["equity"] / eq["gold"]) / (1.0 / eq["gold"].iloc[0])
    rel = np.log(eq["wealth_gold"]).diff().dropna()
    yrs = len(eq) / 240.0
    eq["year"] = pd.to_datetime(eq["date"]).dt.year
    turn_by_year = eq.groupby("year")["cost"].sum() / COST_LEG / 2.0
    m = {
        "trades": trades,
        "turnover_total_oneway": float(turn_tot),
        "turnover_per_year": float(turn_tot / yrs),
        "cost_drag_pct": float(cost_tot * 100),
        "cost_drag_pct_per_year": float(cost_tot / yrs * 100),
        "CAGR_rial": float(eq["equity"].iloc[-1] ** (1 / yrs) - 1),
        "CAGR_gold": float((eq["gold"].iloc[-1] / eq["gold"].iloc[0]) ** (1 / yrs) - 1),
        "terminal_gold": float(eq["wealth_gold"].iloc[-1]),
        "Sharpe_rial": float(np.log(eq["equity"]).diff().dropna().mean()
                             / np.log(eq["equity"]).diff().dropna().std(ddof=1) * np.sqrt(240)),
        "MaxDD_gold": float((eq["wealth_gold"] / eq["wealth_gold"].cummax() - 1).min()),
        "winrate_gold": float((rel > 0).mean()),
    }
    m["turnover_by_year"] = {int(k): round(float(x), 2) for k, x in turn_by_year.items()}
    return eq, m


def main() -> None:
    tags = sys.argv[1:] or ["A1"]
    f = pd.read_parquet("data/processed/features_stage1.parquet")
    f["session_date"] = pd.to_datetime(f["session_date"])
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()

    all_rows, curves = [], {}
    for tag in tags:
        path = ("data/processed/oos_proba.parquet" if tag == "orig"
                else f"data/processed/oos_proba_{tag}.parquet")
        if not Path(path).exists():
            print(f"skip {tag}: {path} missing")
            continue
        p = pd.read_parquet(path)
        p["session_date"] = pd.to_datetime(p["session_date"])
        d = f.merge(p[["session_date", "symbol", "proba"]],
                    on=["session_date", "symbol"], how="inner")
        close = d.pivot(index="session_date", columns="symbol", values="close").sort_index()
        proba = d.pivot(index="session_date", columns="symbol", values="proba").sort_index()
        locked = d.pivot(index="session_date", columns="symbol",
                         values="is_locked_up").sort_index().fillna(0)
        first = proba.dropna(how="all").index[0]
        close = close.loc[first:]
        proba = proba.loc[first:]
        locked = locked.loc[first:]

        for name, v in VARIANTS.items():
            eq, m = run_one(d, close, proba, locked, gold, v)
            m.update({"model": tag, "variant": name})
            all_rows.append(m)
            curves[(tag, name)] = eq
            print(f"{tag:5s} {name:13s} trades={m['trades']:4d} "
                  f"turn/yr={m['turnover_per_year']:.2f} "
                  f"cost={m['cost_drag_pct']:6.1f}% "
                  f"CAGR={m['CAGR_rial']:+.1%} vs gold {m['CAGR_gold']:+.1%} "
                  f"Sharpe={m['Sharpe_rial']:+.2f} MaxDD={m['MaxDD_gold']:.1%} "
                  f"terminal_gold={m['terminal_gold']:.4f}")

    out = pd.DataFrame(all_rows)
    out.to_csv("reports/ablation_backtests.csv", index=False)

    # ---- 3 equity curves vs gold (A1 unless only one model) --------------
    fig, ax = plt.subplots(figsize=(10, 5))
    colours = {"baseline": "#1f5fbf", "filtered": "#b3261e", "low_turnover": "#2e7d32"}
    main_tag = "A2" if any(k[0] == "A2" for k in curves) else ("A1" if any(k[0] == "A1" for k in curves) else tags[0])
    for (tag, name), eq in curves.items():
        if tag != main_tag:
            continue
        ax.plot(eq["date"], eq["wealth_gold"], lw=1.7, color=colours[name],
                label=f"{name} (terminal {eq['wealth_gold'].iloc[-1]:.3f})")
    ax.axhline(1.0, ls="--", color="#666", lw=1.0, label="hold gold")
    ax.set_yscale("log")
    ax.set_title(f"Gold-denominated wealth — ablated model {main_tag}, three allocation rules")
    ax.set_ylabel("wealth / initial (log)")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig("reports/ablation_equity.png", dpi=120)
    print("\nwrote reports/ablation_backtests.csv, reports/ablation_equity.png")


if __name__ == "__main__":
    main()
