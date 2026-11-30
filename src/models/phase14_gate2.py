"""phase14_gate2.py — cost/slippage sweeps + benchmark stress + random baselines."""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            turnover_cost, topk_backtest)

VAL = P14 / "validation"
COSTS = [0.0, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.015, 0.02]


def rebuild_flow_scores(d):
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


def sweep(signal, fwd, k=4, hold=5):
    rows = []
    for c in COSTS:
        import phase14_common as C
        old_f, old_s = C.FEES["TSE"], C.SLIP["TSE"]
        C.FEES["TSE"], C.SLIP["TSE"] = c / 2, c / 2
        try:
            e, info = topk_backtest(signal, fwd, k=k, hold=hold)
        finally:
            C.FEES["TSE"], C.SLIP["TSE"] = old_f, old_s
        s = perf_stats(e / e.iloc[0])
        rows.append({"cost_rt": round(c * 2 * 10000), "bps_rt": round(c * 20000, 0),
                     "cum": s["cum_pct"], "sharpe": s["sharpe"],
                     "dd": s["maxdd_pct"], "fees": info["fees"]})
    return rows


def random_baseline(fwd, k=4, hold=5, seed=0, n=20):
    rng = np.random.default_rng(seed)
    out = []
    cols = list(fwd.columns)
    for b in range(n):
        sig = pd.DataFrame(rng.normal(size=(len(fwd), len(cols))),
                           index=fwd.index, columns=cols)
        e, _ = topk_backtest(sig, fwd, k=k, hold=hold)
        s = perf_stats(e / e.iloc[0])
        out.append(s["cum_pct"])
    a = np.array(out)
    return {"mean": round(float(a.mean()), 1), "sd": round(float(a.std()), 1),
            "max": round(float(a.max()), 1), "p_beat_flow": None}


def main():
    t0 = time.time()
    d = load_tse()
    px, ret, _ = tse_panels(d)
    fwd = px.pct_change(5).shift(-5)
    S = rebuild_flow_scores(d).reindex(fwd.index).fillna(0)
    S = S[S.index.year.isin(YEARS)]
    F = fwd.reindex(S.index)
    cs = sweep(S, F)
    pd.DataFrame(cs).to_csv(VAL / "cost_sensitivity.csv", index=False)
    be = next((r for r in cs if r["cum"] <= 0), None)
    rb = random_baseline(F)
    mom = px.pct_change(20).reindex(S.index).fillna(0)
    me, _ = topk_backtest(mom, F)
    ms = perf_stats(me / me.iloc[0])
    rev = (-mom)
    re_, _ = topk_backtest(rev, F)
    rs = perf_stats(re_ / re_.iloc[0])
    rep = {"cost_curve": cs, "break_even": be, "random_topk": rb,
           "momentum_topk_cum": ms["cum_pct"], "meanrev_topk_cum": rs["cum_pct"],
           "runtime_s": round(time.time() - t0, 1)}
    (VAL / "cost_sensitivity_report.json").write_text(json.dumps(rep, indent=2))
    print(pd.DataFrame(cs).to_string(index=False))
    print("BREAK_EVEN:", be)
    print("RANDOM:", rb, "MOM:", ms["cum_pct"], "REV:", rs["cum_pct"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
