"""phase14_trackE_pairs.py — Track E: statistical arbitrage / pairs."""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import P14, YEARS, load_tse, tse_panels, perf_stats
from phase14_common import turnover_cost


def find_pairs(px_tr):
    from statsmodels.tsa.stattools import coint
    syms = list(px_tr.columns)
    out = []
    for i in range(len(syms)):
        for j in range(i + 1, len(syms)):
            a = px_tr[syms[i]].dropna()
            b = px_tr[syms[j]].dropna()
            idx = a.index.intersection(b.index)
            if len(idx) < 200:
                continue
            try:
                _, p, _ = coint(np.log(a.loc[idx]), np.log(b.loc[idx]))
            except Exception:
                continue
            if p < 0.05:
                la, lb = np.log(a.loc[idx]), np.log(b.loc[idx])
                beta = float(np.polyfit(lb, la, 1)[0])
                sp = la - beta * lb
                hl = max(float(-np.log(2) / (np.polyfit(
                    range(len(sp) - 1),
                    np.diff(sp.values) / (sp.shift(1).dropna().values + 1e-9),
                    1)[0] + 1e-12)), 1.0) if len(sp) > 30 else 60.0
                out.append({"a": syms[i], "b": syms[j], "p": float(p),
                            "beta": beta, "hl": round(min(hl, 250), 1)})
    return sorted(out, key=lambda r: r["p"])[:8]


def trade_pairs(px_te, pairs, entry=2.0, exit_=0.5):
    eq, turn = [1.0], 0.0
    idx = [px_te.index[0]]
    pos = {}
    for t in range(60, len(px_te) - 1):
        window = px_te.iloc[max(0, t - 60):t + 1]
        sig = pd.Series(0.0, index=px_te.columns)
        for pr in pairs:
            a, b, be = pr["a"], pr["b"], pr["beta"]
            la, lb = np.log(window[a] + 1e-9), np.log(window[b] + 1e-9)
            sp = la - be * lb
            z = float((sp.iloc[-1] - sp.mean()) / (sp.std() + 1e-12))
            key = (a, b)
            st = pos.get(key, 0)
            if st == 0 and abs(z) > entry:
                st = -np.sign(z)
            elif st != 0 and abs(z) < exit_:
                st = 0
            pos[key] = st
            if st != 0:
                sig[a] += st * 0.5 / max(len(pairs), 1)
                sig[b] += -st * be * 0.5 / max(len(pairs), 1)
        r = px_te.iloc[t + 1] / px_te.iloc[t] - 1
        prev = trade_pairs._prev if hasattr(trade_pairs, "_prev") else sig * 0
        tday = float((sig - prev).abs().sum())
        turn += tday
        cost = turnover_cost(tday)
        eq.append(eq[-1] * (1 + float((sig * r).sum()) - cost))
        idx.append(px_te.index[t + 1])
        trade_pairs._prev = sig
    if hasattr(trade_pairs, "_prev"):
        del trade_pairs._prev
    e = pd.Series(eq, index=pd.DatetimeIndex(idx))
    return e, {"turnover": round(turn, 1), "fees": round(turnover_cost(turn), 3),
               "npairs": len(pairs)}


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", type=Path, default=P14 / "trackE")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    px, ret, vol = tse_panels(d)
    curves, info_all, pair_book = [], {}, {}
    for Y in YEARS:
        tr = px[px.index.year.isin([Y - 2, Y - 1])].dropna(axis=1, how="all")
        te = px[px.index.year == Y].dropna(axis=1, how="all")
        cols = [c for c in tr.columns if c in te.columns]
        pairs = find_pairs(tr[cols])
        pair_book[Y] = pairs
        e, info = trade_pairs(te[cols], pairs)
        e = e / e.iloc[0]
        curves.append(e)
        info_all[Y] = info
    allret = pd.concat([(e.pct_change().dropna()) for e in curves])
    E = (1 + allret[~allret.index.duplicated(keep="first")]).cumprod()
    E.iloc[0] = 1.0
    E = E / E.iloc[0]
    s = perf_stats(E)
    tot_turn = sum(v["turnover"] for v in info_all.values())
    s.update({"strategy": "E_PAIRS", "turnover": round(tot_turn, 1),
              "fees": round(turnover_cost(tot_turn), 3),
              "npairs": int(np.mean([v["npairs"] for v in info_all.values()]))})
    E.to_csv(a.outdir / "equity_pairs.csv")
    (a.outdir / "metrics.json").write_text(json.dumps(
        {"summary": [s], "pairs": pair_book, "per_year": info_all,
         "runtime_s": round(time.time() - t0, 1)}, indent=2))
    print(pd.DataFrame([s]).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
