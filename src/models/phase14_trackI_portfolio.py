"""phase14_trackI_portfolio.py — Track I: construction horse-race."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            turnover_cost)


def weights_hrp(cov):
    from scipy.cluster.hierarchy import linkage
    from scipy.spatial.distance import squareform
    corr = pd.DataFrame(np.corrcoef(cov.values.T), index=cov.index,
                        columns=cov.index).fillna(0)
    dist = np.sqrt(np.clip(1 - corr, 0, 2))
    link = linkage(squareform(dist, checks=False), "single")
    order = list(corr.index)
    # quasi-diagonal bisection
    from scipy.cluster.hierarchy import leaves_list
    order = [corr.index[i] for i in leaves_list(link)]
    w = pd.Series(1.0, index=order)
    clusters = [order]
    while clusters:
        c = clusters.pop()
        if len(c) == 1:
            continue
        h = len(c) // 2
        c1, c2 = c[:h], c[h:]
        v1 = float(np.diag(cov.loc[c1, c1]).mean())
        v2 = float(np.diag(cov.loc[c2, c2]).mean())
        a = 1 - v1 / (v1 + v2 + 1e-12)
        w[c1] *= a
        w[c2] *= (1 - a)
        clusters += [c1, c2]
    return w / w.sum()


def run(ret, lookback=60, reb=20):
    dates = ret.index[ret.index.year.isin(YEARS)]
    out = {}
    for name in ("EW", "IV", "RP", "MV", "HRP"):
        eq, turn = [1.0], 0.0
        idx, w_prev = [dates[0]], None
        cols = ret.columns
        for i in range(lookback, len(dates) - reb, reb):
            win = ret.loc[dates[i - lookback]:dates[i - 1]]
            mu, cov = win.mean() * 252, win.cov() * 252 + np.eye(len(cols)) * 1e-6
            vol = np.sqrt(np.diag(cov.values)) + 1e-9
            if name == "EW":
                w = pd.Series(1 / len(cols), index=cols)
            elif name in ("IV", "RP"):
                w = pd.Series(1 / vol, index=cols)
                w /= w.sum()
            elif name == "HRP":
                w = weights_hrp(pd.DataFrame(cov, index=cols, columns=cols))
            else:
                try:
                    inv = np.linalg.inv(cov.values)
                    w = pd.Series(inv @ mu.values, index=cols)
                    w = w.clip(0)
                    w /= (w.sum() + 1e-12)
                except Exception:
                    w = pd.Series(1 / len(cols), index=cols)
            w_prev0 = w_prev if w_prev is not None else w * 0
            t = float((w - w_prev0).abs().sum())
            turn += t
            cost = turnover_cost(t) / reb
            seg = ret.loc[dates[i]:dates[i + reb - 1]]
            for dt, row in seg.iterrows():
                eq.append(eq[-1] * (1 + float((row * w).sum()) - cost))
                idx.append(dt)
            w_prev = w
        e = pd.Series(eq, index=pd.DatetimeIndex(idx))
        e = e[~e.index.duplicated(keep="first")].sort_index()
        s = perf_stats(e / e.iloc[0])
        s.update({"strategy": f"I_{name}", "turnover": round(turn, 1),
                  "fees": round(turnover_cost(turn), 3)})
        out[name] = (s, e)
    return out


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", type=Path, default=P14 / "trackI")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    px, ret, vol = tse_panels(d)
    out = run(ret.fillna(0))
    rows = []
    for k, (s, e) in out.items():
        rows.append(s)
        e.to_csv(a.outdir / f"equity_{k}.csv")
    (a.outdir / "metrics.json").write_text(json.dumps(
        {"summary": rows, "runtime_s": round(time.time() - t0, 1)}, indent=2))
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
