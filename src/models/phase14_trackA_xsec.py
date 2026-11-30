"""phase14_trackA_xsec.py — Track A: cross-sectional ranking (LGBM/XGB rankers)."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            rank_ic, topk_backtest)

FEATS = ["rsi_14", "macd_hist", "dist_sma_12", "dist_sma_26", "vol_ratio_30",
         "volatility_20", "mfi_14", "cmf_20", "amihud_illiq_20",
         "corwin_schultz_spread", "ob_imbalance", "buyer_power_ratio",
         "net_money_flow_20", "volume_log_change", "bb_pct_b", "bb_width",
         "hl_range_pct", "close_location"]


def build_long(d):
    g = d.copy()
    g["fwd5"] = g.groupby("Symbol")["Close"].transform(lambda s: s.shift(-5) / s - 1)
    g = g.dropna(subset=["fwd5"] + FEATS)
    return g


def wf_scores(g, model="lgbm"):
    scores, ics = {}, []
    for Y in YEARS:
        tr = g[g["DateTime"].dt.year.isin([Y - 2, Y - 1])]
        te = g[g["DateTime"].dt.year == Y]
        Xtr, ytr = tr[FEATS].fillna(0), tr["fwd5"]
        Xte = te[FEATS].fillna(0)
        qtr = tr.groupby("DateTime", sort=False).size().tolist()
        # causal per-date rank gains (integers 0..n-1): rankers need int labels
        ytr_rank = tr.groupby("DateTime", sort=False)["fwd5"].rank(
            method="first", ascending=True).astype(int).sub(1)
        if model == "lgbm":
            import lightgbm as lgb
            m = lgb.LGBMRanker(n_estimators=200, learning_rate=0.05,
                               num_leaves=31, min_child_samples=50,
                               verbose=-1, random_state=0)
            m.fit(Xtr, ytr_rank, group=qtr)
            p = m.predict(Xte)
        else:
            import xgboost as xgb
            m = xgb.XGBRanker(n_estimators=200, learning_rate=0.05,
                              max_depth=5, subsample=0.8, random_state=0,
                              verbosity=0)
            qte = te.groupby("DateTime").size().tolist()
            yte_rank = te.groupby("DateTime", sort=False)["fwd5"].rank(
                method="first", ascending=True).astype(int).sub(1)
            m.fit(Xtr, ytr_rank, group=qtr, verbose=False)
            p = m.predict(Xte)
        te = te.copy()
        te["pred"] = p
        piv = te.pivot(index="DateTime", columns="Symbol", values="pred")
        scores[Y] = piv
        fwd = te.pivot(index="DateTime", columns="Symbol", values="fwd5")
        ics.append({**rank_ic(piv, fwd), "year": Y})
    S = pd.concat(scores).sort_index()
    if isinstance(S.index, pd.MultiIndex):
        S.index = S.index.get_level_values(-1)
        S = S[~S.index.duplicated(keep="first")].sort_index()
    return S, ics


def main(argv=None):
    t0 = time.time()
    a = argparse.ArgumentParser()
    a.add_argument("--model", default="lgbm", choices=["lgbm", "xgb"])
    a.add_argument("--k", type=int, default=4)
    a.add_argument("--hold", type=int, default=5)
    a.add_argument("--outdir", type=Path, default=P14 / "trackA")
    a = a.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    g = build_long(d)
    px, ret, vol = tse_panels(d)
    fwd = px.pct_change(5).shift(-5)
    S, ics = wf_scores(g, a.model)
    rows, reg = [], {"model": a.model, "ics": ics, "k": a.k, "hold": a.hold}
    for name, kw in (("LONG_TOP", {}), ("SHORT_BOT", {"short": True})):
        e, info = topk_backtest(S, fwd, k=a.k, hold=a.hold, **kw)
        s = perf_stats(e)
        s.update({"strategy": f"A_{a.model}_{name}_k{a.k}", **info})
        rows.append(s)
        e.to_csv(a.outdir / f"equity_{a.model}_{name}.csv")
    ew = (1 + ret.mean(axis=1)).cumprod()
    ew = ew[ew.index.year.isin(YEARS)] / ew[ew.index.year.isin(YEARS)].iloc[0]
    s = perf_stats(ew)
    s.update({"strategy": "BENCH_TSE_EW", "turnover": 0.0, "fees": 0.0,
              "rebalances": 0})
    rows.append(s)
    reg.update({"summary": rows, "runtime_s": round(time.time() - t0, 1)})
    (a.outdir / f"metrics_{a.model}.json").write_text(json.dumps(reg, indent=2))
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
