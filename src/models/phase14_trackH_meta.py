"""phase14_trackH_meta.py — Track H: meta-labeling (filter, not predict)."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            turnover_cost)

FEATS = ["rsi_14", "macd_hist", "dist_sma_12", "vol_ratio_30",
         "volatility_20", "mfi_14", "amihud_illiq_20", "buyer_power_ratio",
         "net_money_flow_20", "bb_width"]


def baseline_trades(d):
    """Donchian-20 breakout baseline -> trade-level table (causal)."""
    out = []
    for sym, g in d.groupby("Symbol"):
        g = g.sort_values("DateTime").reset_index(drop=True)
        hi = g["High"].rolling(20).max().shift(1)
        lo = g["Low"].rolling(20).min().shift(1)
        pos, entry = 0, 0.0
        for i in range(21, len(g) - 10):
            c = g.loc[i, "Close"]
            if pos == 0 and c > hi[i]:
                pos, entry = 1, c
                eidx = i
            elif pos == 1 and (c < lo[i] or i - eidx >= 10):
                ret = c / entry - 1 - 0.014  # net of TSE rt+slip approx
                out.append({"Symbol": sym, "date": g.loc[i, "DateTime"],
                            "ret": ret, "good": int(ret > 0),
                            **{f: g.loc[eidx, f] for f in FEATS}})
                pos = 0
    return pd.DataFrame(out)


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", type=Path, default=P14 / "trackH")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    T = baseline_trades(d)
    base_ret = float(T["ret"].sum()) if len(T) else 0.0
    res = {"n_trades": int(len(T)), "base_sum_ret": round(base_ret, 3)}
    if len(T) < 50:
        res.update({"note": "too few baseline trades"})
    else:
        import lightgbm as lgb
        from sklearn.metrics import roc_auc_score
        aucs, gains = [], []
        for Y in YEARS:
            tr, te = T[T["date"].dt.year < Y], T[T["date"].dt.year == Y]
            if len(tr) < 30 or len(te) < 10:
                continue
            m = lgb.LGBMClassifier(n_estimators=150, learning_rate=0.05,
                                   num_leaves=15, min_child_samples=30,
                                   verbose=-1, random_state=0)
            m.fit(tr[FEATS].fillna(0), tr["good"])
            pr = m.predict_proba(te[FEATS].fillna(0))[:, 1]
            aucs.append({"year": Y,
                         "auc": round(float(roc_auc_score(te["good"], pr)), 3)})
            keep = pr >= 0.5
            gains.append({"year": Y,
                          "base": round(float(te["ret"].sum()), 3),
                          "filtered": round(float(te.loc[keep, "ret"].sum()), 3),
                          "kept": int(keep.sum()), "total": int(len(te))})
        res.update({"aucs": aucs, "gains": gains})
    (a.outdir / "metrics.json").write_text(json.dumps(
        {"summary": [res], "runtime_s": round(time.time() - t0, 1)}, indent=2))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
