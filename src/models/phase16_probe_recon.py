"""Corrected reconstruction: treat 0 as 'unchanged in this event' per SIDE
(bid panel / ask panel separately, NaN->unbounded ffill), then test:
- cross bp1 > ap1 in-session
- level ordering per side
- prints outside reconstructed [bp1, ap1] (tape vs book consistency)
Also count bid-zero rows across all files (asymmetry check).
"""
import glob
import sys
import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")


def sec(h):
    h = h.astype("int64")
    return ((h // 10000) * 3600 + (h // 100 % 100) * 60 + h % 100)


def recon(path):
    d = pd.read_parquet(path)
    d["ts"] = pd.to_datetime(d.hEven.astype("int64").astype(str).str.zfill(6),
                             format="%H%M%S")
    d = d.drop_duplicates(subset=["ts", "number", "pMeDem", "qTitMeDem",
                                  "pMeOf", "qTitMeOf", "refID"],
                          keep="last")
    bid = d[d.pMeDem > 0].copy()
    ask = d[d.pMeOf > 0].copy()
    wide = {}
    for tag, sub, pcol in [("b", bid, "pMeDem"), ("a", ask, "pMeOf")]:
        for lvl in range(1, 6):
            s = sub[sub.number == lvl].set_index("ts")[pcol]
            # per-second keep-last already by drop_duplicates+groupby below
            s = s.groupby(level=0).last().sort_index()
            wide[f"{tag}{lvl}"] = s
    # union index per side
    out = {}
    for tag in ("b", "a"):
        cols = [wide[f"{tag}{i}"] for i in range(1, 6)]
        idx = cols[0].index
        for c in cols[1:]:
            idx = idx.union(c.index)
        df = pd.DataFrame({f"{tag}{i}": wide[f"{tag}{i}"].reindex(idx)
                           for i in range(1, 6)}, index=idx)
        df = df.sort_index().ffill()
        out[tag] = df
    return d, out["b"], out["a"]


total_bid0 = 0
print("file                rows  b0     a0     cross  viol_b viol_a "
      "print_out% (n)")
worst = []
for path in sorted(glob.glob(".cache/phase16/raw_l2/*.parquet")):
    name = path.split("\\")[-1].split(".")[0]
    d = pd.read_parquet(path)
    b0 = int(((d.pMeDem <= 0) & (d.qTitMeDem <= 0)).sum())
    a0 = int(((d.pMeOf <= 0) & (d.qTitMeOf <= 0)).sum())
    total_bid0 += b0
    if a0 == 0 and b0 == 0:
        continue
    d2, bb, aa = recon(path)
    hh = bb.index.hour * 100 + bb.index.minute
    inb = bb[(hh >= 900) & (hh <= 1230) | ((hh >= 1300) & (hh <= 1500))]
    ina = aa.reindex(inb.index)
    cross = ((inb.b1 > ina.a1) & ina.a1.notna() & inb.b1.notna())
    viol_b = int(((inb.b1 < inb.b2) | (inb.b2 < inb.b3) | (inb.b3 < inb.b4)
                  | (inb.b4 < inb.b5)).sum())
    viol_a = int(((ina.a1 > ina.a2) | (ina.a2 > ina.a3) | (ina.a3 > ina.a4)
                  | (ina.a4 > ina.a5)).fillna(False).sum())
    # tape consistency: print in [bp1 - tol, ap1 + tol]; tol = 1 tick? use strict
    tp = pd.read_parquet(path.replace("raw_l2", "raw_tape"))
    tp["ts"] = pd.to_datetime(tp.hEven.astype("int64").astype(str).str.zfill(6),
                              format="%H%M%S")
    tp = tp.drop_duplicates("ts", keep="last")
    bp = bb.b1.reindex(tp.ts, method="ffill").values
    ap = aa.a1.reindex(tp.ts, method="ffill").values
    pr = tp.pTran.values
    ok = (~np.isnan(bp)) & (~np.isnan(ap))
    inside = (pr >= bp) & (pr <= ap)
    out_pct = 100.0 * int((~inside & ok).sum()) / max(int(ok.sum()), 1)
    c = int(cross.sum())
    print(f"{name:20s} {len(d2):5d} {b0:5d} {a0:6d} {c:6d} "
          f"{viol_b:6d} {viol_a:6d} {out_pct:7.2f} ({int(ok.sum())})")
    worst.append((name, c, viol_b, viol_a, out_pct))

print("total bid-zero rows across all files:", total_bid0)
print("cross totals:", sum(w[1] for w in worst),
      "viol_b:", sum(w[2] for w in worst),
      "viol_a:", sum(w[3] for w in worst))
