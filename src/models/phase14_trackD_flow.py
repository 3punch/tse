"""phase14_trackD_flow.py — Track D: flow-based signals (abnormal volume etc)."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            topk_backtest)


def flow_scores(d):
    g = d.copy()
    g["vol_ma20"] = g.groupby("Symbol")["Volume"].transform(
        lambda s: s.rolling(20, min_periods=10).mean())
    g["abvol"] = g["Volume"] / g["vol_ma20"] - 1
    g["vol_acc"] = g.groupby("Symbol")["Volume"].transform(
        lambda s: s.pct_change(5))
    g["turn_spike"] = (g["vol_ratio_30"] - 1).fillna(0)
    g["illiq_chg"] = g.groupby("Symbol")["amihud_illiq_20"].transform(
        lambda s: s.pct_change(5)).fillna(0)
    g["flow"] = (g["abvol"].fillna(0).clip(-3, 3)
                 + g["vol_acc"].fillna(0).clip(-3, 3)
                 + g["turn_spike"].clip(-3, 3)
                 - g["illiq_chg"].clip(-3, 3)
                 + g["net_money_flow_20"].fillna(0).clip(-1, 1))
    return g.pivot(index="DateTime", columns="Symbol", values="flow")


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, default=4)
    p.add_argument("--hold", type=int, default=5)
    p.add_argument("--outdir", type=Path, default=P14 / "trackD")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    px, ret, vol = tse_panels(d)
    S = flow_scores(d)
    fwd = px.pct_change(5).shift(-5)
    e, info = topk_backtest(S, fwd, k=a.k, hold=a.hold)
    s = perf_stats(e)
    s.update({"strategy": "D_FLOW_TOP", **info})
    e.to_csv(a.outdir / "equity_flow.csv")
    (a.outdir / "metrics.json").write_text(json.dumps(
        {"summary": [s], "runtime_s": round(time.time() - t0, 1)}, indent=2))
    print(pd.DataFrame([s]).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
