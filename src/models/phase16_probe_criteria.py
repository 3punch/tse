"""Measure the corrected criterion quantities across all 62 L2 files:
1) both-sides-empty rows, negatives (bad-values test)
2) raw 5-row single-refID dump ordering EXCLUDING zero pairs (pre-registered
   order-viol metric with zero-artifact removed)
3) side-wise reconstruction: in-session top violations vs deep violations,
   strict-cross.
Also tape bad values."""
import glob
import sys

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CORE = [(90000, 123000), (130000, 150000)]

tot = dict(both_empty=0, neg=0, dump_viol=0, dumps=0, top=0, deep=0,
           cross=0, rows=0, tape_bad=0, tape_rows=0)
top_files = []
for path in sorted(glob.glob(".cache/phase16/raw_l2/*.parquet")):
    name = path.split("\\")[-1].split(".")[0]
    d = pd.read_parquet(path)
    tot["rows"] += len(d)
    both0 = ((d.pMeDem <= 0) & (d.qTitMeDem <= 0) &
             (d.pMeOf <= 0) & (d.qTitMeOf <= 0)).sum()
    neg = int((d[["pMeDem", "pMeOf", "qTitMeDem", "qTitMeOf"]] < 0).sum().sum())
    tot["both_empty"] += int(both0)
    tot["neg"] += neg

    d["ts"] = pd.to_datetime(d.hEven.astype(str).str.zfill(6),
                             format="%H%M%S", errors="coerce")
    ded = d.dropna(subset=["ts"]).drop_duplicates(
        subset=[c for c in d.columns if c not in ("ts",)], keep="last")

    # raw single-refID 5-row dumps: ordering on nonzero adjacent pairs only
    for t, g in ded.groupby("ts"):
        if len(g) != 5 or g.refID.nunique() != 1:
            continue
        g = g.sort_values("number")
        if sorted(g.number.tolist()) != [1, 2, 3, 4, 5]:
            continue
        tot["dumps"] += 1
        bp, ap = g.pMeDem.to_numpy(), g.pMeOf.to_numpy()
        bad = False
        for i in range(4):
            if bp[i] > 0 and bp[i + 1] > 0 and bp[i] < bp[i + 1]:
                bad = True
            if ap[i] > 0 and ap[i + 1] > 0 and ap[i] > ap[i + 1]:
                bad = True
        tot["dump_viol"] += int(bad)

    # side-wise recon
    panels_b, panels_a = {}, {}
    for lvl in range(1, 6):
        g = (ded[ded.number == lvl].sort_values("ts")
             .drop_duplicates("ts", keep="last").set_index("ts"))
        panels_b[f"bp{lvl}"] = g.pMeDem.where(g.pMeDem > 0)
        panels_b[f"bq{lvl}"] = g.qTitMeDem.where(g.qTitMeDem > 0)
        panels_a[f"ap{lvl}"] = g.pMeOf.where(g.pMeOf > 0)
        panels_a[f"aq{lvl}"] = g.qTitMeOf.where(g.qTitMeOf > 0)
    B = pd.DataFrame(panels_b).sort_index().ffill()
    A = pd.DataFrame(panels_a).sort_index().ffill()
    W = B.join(A, how="outer")
    hh = (W.index.hour * 10000 + W.index.minute * 100 + W.index.second)
    hh = pd.Series(hh.to_numpy(), index=W.index)
    core = (hh.between(*CORE[0]) | hh.between(*CORE[1])).to_numpy()
    Wi = W[core]
    top = ((Wi.bp1 < Wi.bp2) | (Wi.ap1 > Wi.ap2)).sum()
    deep = ((Wi.bp2 < Wi.bp3) | (Wi.bp3 < Wi.bp4) | (Wi.bp4 < Wi.bp5) |
            (Wi.ap2 > Wi.ap3) | (Wi.ap3 > Wi.ap4) | (Wi.ap4 > Wi.ap5))
    deep = int(deep.fillna(False).sum() - ((Wi.bp1 < Wi.bp2) |
               (Wi.ap1 > Wi.ap2)).fillna(False).mul(0).sum())  # all deep pairs
    cross = ((Wi.bp1 > Wi.ap1) & Wi.bp1.notna() & Wi.ap1.notna()).sum()
    tot["top"] += int(top)
    tot["deep"] += int(deep)
    tot["cross"] += int(cross)
    if top:
        top_files.append((name, int(top), int(deep)))

print("L2 totals:", tot)
print("files with top-of-book violations:", top_files)

for path in sorted(glob.glob(".cache/phase16/raw_tape/*.parquet")):
    d = pd.read_parquet(path)
    tot["tape_rows"] += len(d)
    tot["tape_bad"] += int(((d.pTran <= 0) | (d.qTitTran <= 0)).sum())
print("tape rows:", tot["tape_rows"], "tape bad:", tot["tape_bad"])
