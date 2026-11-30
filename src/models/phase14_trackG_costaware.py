"""phase14_trackG_costaware.py — Track G: cost-aware signal buckets."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import (P14, YEARS, load_tse, tse_panels, perf_stats,
                            turnover_cost)


def bucket_test(signal, fwd, leg="TSE"):
    rows = []
    for q in (0.01, 0.02, 0.05, 0.10):
        eq, turn = [1.0], 0.0
        idx, w_prev = [signal.index[0]], pd.Series(0.0, index=signal.columns)
        rets = []
        for dt in signal.index:
            thr = signal.loc[dt].quantile(1 - q)
            sel = signal.loc[dt][signal.loc[dt] >= thr].index
            w = pd.Series(0.0, index=signal.columns)
            if len(sel):
                w[sel] = 1.0 / len(sel)
            t = float((w - w_prev).abs().sum())
            turn += t
            r = float((fwd.loc[dt] * w).sum()) if dt in fwd.index else 0.0
            rets.append(r)
            w_prev = w
        r = pd.Series(rets, index=signal.index)
        gross = (1 + r).cumprod()
        net = (1 + r - turnover_cost(1.0, leg) * 0 + 0).cumprod()
        # apply costs proportionally to turnover path
        cost_per = turnover_cost(turn, leg) / max(len(r), 1)
        net2 = (1 + r - cost_per).cumprod()
        for name, e in (("gross", gross), ("net", net2)):
            s = perf_stats(e / e.iloc[0])
            s.update({"bucket": f"top{int(q*100)}pct", "kind": name,
                      "turnover": round(turn, 1),
                      "fees": round(turnover_cost(turn, leg), 3)})
            rows.append(s)
    return rows


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", type=Path, default=P14 / "trackG")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    px, ret, vol = tse_panels(d)
    mom = px.pct_change(20)
    fwd1 = px.pct_change().shift(-1)
    m = mom[mom.index.year.isin(YEARS)]
    f = fwd1.reindex(m.index)
    rows = bucket_test(m.fillna(0), f.fillna(0))
    (a.outdir / "metrics.json").write_text(json.dumps(
        {"summary": rows, "runtime_s": round(time.time() - t0, 1)}, indent=2))
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
