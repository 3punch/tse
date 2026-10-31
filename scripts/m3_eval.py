"""M3 evaluation — overlay performance, calibration and the optimal threshold.

For every model tag: run the bi-weekly selective overlay (30% in the Top-1
name when its probability clears the threshold, rest in gold) at the real TSE
cost of 1.25% round trip, gross and net, and report gold-relative CAGR.

Calibration: reliability curve over the 0.45-0.75 band and the threshold that
maximises precision x recall (F1) on the pooled out-of-sample predictions.

Outputs
  reports/m3_results.csv
  reports/m3_calibration.png
  reports/m3_equity.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import precision_recall_curve  # noqa: E402

import sys
TAGS = sys.argv[1:] or ["A2", "h10", "h3", "news"]
COST_LEG = 0.00625          # 0.37% buy + 0.88% sell = 1.25% round trip
WEEK = 10
SLEEVE = 0.30
TDY = 240.0


def load_features():
    f = pd.read_parquet("data/processed/features_stage1.parquet")
    f["session_date"] = pd.to_datetime(f["session_date"])
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    return f, gold


def run_overlay(f, gold, tag, threshold, cost_leg):
    p = pd.read_parquet(f"data/processed/oos_proba_{tag}.parquet")
    p["session_date"] = pd.to_datetime(p["session_date"])
    d = f.merge(p[["session_date", "symbol", "proba"]], on=["session_date", "symbol"])
    close = d.pivot(index="session_date", columns="symbol", values="close").sort_index()
    proba = d.pivot(index="session_date", columns="symbol", values="proba").sort_index()
    locked = d.pivot(index="session_date", columns="symbol",
                     values="is_locked_up").sort_index().fillna(0)
    first = proba.dropna(how="all").index[0]
    close, proba, locked = close.loc[first:], proba.loc[first:], locked.loc[first:]

    g = gold.reindex(pd.DatetimeIndex(close.index)).ffill()
    r_gold = g.pct_change().fillna(0.0)
    rel = (1.0 + close.pct_change()).div(1.0 + r_gold, axis=0) - 1.0

    w = pd.Series(0.0, index=close.columns)
    wealth, rows = 1.0, []
    trades, cost_tot = 0, 0.0
    for i, day in enumerate(close.index):
        cost = 0.0
        if i % WEEK == 0 and i > 0 and day in proba.index:
            pr = proba.loc[day].dropna().sort_values(ascending=False)
            tgt = pd.Series(0.0, index=close.columns)
            if len(pr) and pr.iloc[0] > threshold and locked.loc[day, pr.index[0]] < 0.5:
                tgt[pr.index[0]] = SLEEVE
            dw = float((tgt - w).abs().sum())
            if dw > 1e-9:
                cost = dw * cost_leg
                w, trades = tgt, trades + 1
        r = float((w * rel.loc[day].fillna(0.0)).sum()) if i else 0.0
        wealth *= (1.0 + r - cost)
        cost_tot += cost
        rows.append({"date": day, "wealth_gold": wealth})
    eq = pd.DataFrame(rows)
    yrs = len(eq) / TDY
    g_ratio = float(g.iloc[-1] / g.iloc[0])
    rw = eq["wealth_gold"].pct_change().dropna()
    return eq, {
        "tag": tag, "threshold": threshold,
        "CAGR_vs_gold": float(eq["wealth_gold"].iloc[-1] ** (1 / yrs) - 1),
        "CAGR_absolute": float((eq["wealth_gold"].iloc[-1] * g_ratio) ** (1 / yrs) - 1),
        "terminal_gold": float(eq["wealth_gold"].iloc[-1]),
        "Sharpe": float(rw.mean() / rw.std(ddof=1) * np.sqrt(TDY)) if rw.std(ddof=1) else 0.0,
        "MaxDD": float((eq["wealth_gold"] / eq["wealth_gold"].cummax() - 1).min()),
        "trades": trades, "cost_pct": float(cost_tot * 100),
    }


def calibration(tag):
    p = pd.read_parquet(f"data/processed/oos_proba_{tag}.parquet")
    v = p.dropna(subset=["proba", "label"])
    if not len(v):
        return None, None
    prec, rec, thr = precision_recall_curve(v["label"], v["proba"])
    f1 = 2 * prec * rec / (prec + rec + 1e-12)
    best = float(thr[np.argmax(f1[:-1])])
    # reliability in the 0.45-0.75 band
    bins = np.arange(0.40, 0.81, 0.05)
    v = v.assign(bin=pd.cut(v["proba"], bins))
    rel = v.groupby("bin", observed=True).agg(
        pred=("proba", "mean"), obs=("label", "mean"), n=("label", "size"))
    return rel, {"tag": tag, "best_f1_threshold": best,
                 "best_f1": float(np.max(f1)),
                 "base_rate": float(v["label"].mean())}


def main() -> None:
    f, gold = load_features()
    rows, curves, cals, calstats = [], {}, {}, []

    for tag in TAGS:
        if not Path(f"data/processed/oos_proba_{tag}.parquet").exists():
            print(f"skip {tag}")
            continue
        rel, st = calibration(tag)
        if st is None:
            print(f"skip {tag} (no resolved labels)")
            continue
        cals[tag] = rel
        calstats.append(st)
        # use the F1-optimal threshold, not a hardcoded 0.55
        thr = st["best_f1_threshold"]
        for basis, cost in (("gross", 0.0), ("net", COST_LEG)):
            eq, m = run_overlay(f, gold, tag, thr, cost)
            m["cost_basis"] = basis
            rows.append(m)
            if basis == "net":
                curves[tag] = eq
            print(f"{tag:5s} thr={thr:.3f} {basis:5s} CAGR_vs_gold={m['CAGR_vs_gold']:+.1%} "
                  f"Sharpe={m['Sharpe']:+.2f} MaxDD={m['MaxDD']:.1%} trades={m['trades']:3d} "
                  f"cost={m['cost_pct']:5.1f}% terminal={m['terminal_gold']:.4f}")

    out = pd.DataFrame(rows)
    out.to_csv("reports/m3_results.csv", index=False)
    pd.DataFrame(calstats).to_csv("reports/m3_calibration_stats.csv", index=False)

    # ---- reliability diagram
    fig, ax = plt.subplots(figsize=(5.5, 5))
    ax.plot([0.35, 0.8], [0.35, 0.8], "--", color="#999", lw=1, label="perfect")
    for tag, rel in cals.items():
        if rel is None or rel.empty:
            continue
        ax.plot(rel["pred"], rel["obs"], "o-", lw=1.4, ms=4, label=tag)
    ax.set_xlabel("predicted probability")
    ax.set_ylabel("observed frequency")
    ax.set_title("Reliability, 0.40-0.80 band")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig("reports/m3_calibration.png", dpi=120)

    # ---- equity curves
    fig, ax = plt.subplots(figsize=(10, 5))
    for tag, eq in curves.items():
        ax.plot(eq["date"], eq["wealth_gold"], lw=1.7, label=f"{tag} (net {eq['wealth_gold'].iloc[-1]:.3f})")
    ax.axhline(1.0, ls="--", color="#b3261e", lw=1.1, label="gold")
    ax.set_title("Bi-weekly selective overlay, gold units (net of 1.25% round trip)")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig("reports/m3_equity.png", dpi=120)
    print("\nwrote reports/m3_results.csv, m3_calibration.png, m3_equity.png")


if __name__ == "__main__":
    main()
