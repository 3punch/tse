"""Side-wise reconstruction + recency repair: when an adjacent-pair ordering
violation occurs, the level whose LAST ARCHIVED RECORD is older is stale
(the book cannot physically be misordered; equal-ts contradictions cannot
occur — raw dumps verified 0 violations). Drop stale level -> NaN until its
next archived record. Count residual top/deep violations + cross."""
import glob
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CORE = [(90000, 123000), (130000, 150000)]

tot = dict(top0=0, top=0, deep0=0, deep=0, cross=0, dropped=0,
           rows_insession=0)
per_file = []
for path in sorted(glob.glob(".cache/phase16/raw_l2/*.parquet")):
    name = path.split("\\")[-1].split(".")[0]
    d = pd.read_parquet(path)
    d["ts"] = pd.to_datetime(d.hEven.astype(str).str.zfill(6),
                             format="%H%M%S", errors="coerce")
    ded = (d.dropna(subset=["ts"])
           .sort_values(["ts", "refID"])
           .drop_duplicates(subset=[c for c in d.columns if c != "ts"],
                            keep="last"))
    px, rec = {}, {}
    for lvl in range(1, 6):
        g = (ded[ded.number == lvl].sort_values(["ts", "refID"])
             .drop_duplicates("ts", keep="last").set_index("ts"))
        px[f"bp{lvl}"] = g.pMeDem.where(g.pMeDem > 0)
        px[f"ap{lvl}"] = g.pMeOf.where(g.pMeOf > 0)
        rec[f"bp{lvl}"], rec[f"ap{lvl}"] = g.index, g.index
    B = pd.DataFrame({k: px[k] for k in px if k[0] == "b"}).sort_index().ffill()
    A = pd.DataFrame({k: px[k] for k in px if k[0] == "a"}).sort_index().ffill()
    # last-update timestamps per level, ffilled the same way
    Tb = pd.DataFrame({k: pd.Series(rec[k].to_numpy(), index=rec[k])
                       for k in rec if k[0] == "b"}).sort_index().ffill()
    Ta = pd.DataFrame({k: pd.Series(rec[k].to_numpy(), index=rec[k])
                       for k in rec if k[0] == "a"}).sort_index().ffill()
    W, T = B.join(A), B.index.to_series().to_frame(name="_").set_index("_") \
        if False else None
    T = Tb.join(Ta)

    def viol_count(Wi):
        t = int(((Wi.bp1 < Wi.bp2) | (Wi.ap1 > Wi.ap2)).fillna(False).sum())
        ddeep = int(((Wi.bp2 < Wi.bp3) | (Wi.bp3 < Wi.bp4) |
                     (Wi.bp4 < Wi.bp5) | (Wi.ap2 > Wi.ap3) |
                     (Wi.ap3 > Wi.ap4) | (Wi.ap4 > Wi.ap5))
                    .fillna(False).sum())
        c = int(((Wi.bp1 > Wi.ap1) & Wi.bp1.notna() & Wi.ap1.notna()).sum())
        return t, ddeep, c

    hh = pd.Series((W.index.hour * 10000 + W.index.minute * 100 +
                    W.index.second).to_numpy(), index=W.index)
    core = (hh.between(*CORE[0]) | hh.between(*CORE[1])).to_numpy()
    Wi = W[core]
    t0, d0, c0 = viol_count(Wi)

    # recency repair (full-day, then re-measure in-session)
    dropped = 0
    for _ in range(10):
        pairs = [("bp", 1, 2, "b"), ("bp", 2, 3, "b"), ("bp", 3, 4, "b"),
                 ("bp", 4, 5, "b"), ("ap", 1, 2, "a"), ("ap", 2, 3, "a"),
                 ("ap", 3, 4, "a"), ("ap", 4, 5, "a")]
        any_fix = False
        for p, i, j, side in pairs:
            x, y = W[f"{p}{i}"], W[f"{p}{j}"]
            bad = ((x < y) if side == "b" else (x > y)) & x.notna() & y.notna()
            if not bad.any():
                continue
            tx, ty = T[f"{p}{i}"], T[f"{p}{j}"]
            older = (tx < ty) & bad          # i stale -> drop i
            newer = (ty < tx) & bad          # j stale -> drop j
            keep = ~bad & ~(tx == ty)        # equal-ts: leave (shouldn't happen)
            W.loc[older, f"{p}{i}"] = np.nan if False else W.loc[older, f"{p}{i}"].where(False)
            # drop stale side
            if older.any():
                W.loc[older, f"{p}{i}"] = None
                dropped += int(older.sum())
                any_fix = True
            if newer.any():
                W.loc[newer, f"{p}{j}"] = None
                dropped += int(newer.sum())
                any_fix = True
        if not any_fix:
            break
    # re-ffill after drops (values may return on next record)
    W = W.sort_index().ffill()
    Wi = W[core]
    t1, d1, c1 = viol_count(Wi)
    tot["top0"] += t0
    tot["deep0"] += d0
    tot["top"] += t1
    tot["deep"] += d1
    tot["cross"] += c1
    tot["dropped"] += dropped
    tot["rows_insession"] += int(len(Wi))
    if t0 or t1:
        per_file.append((name, t0, t1, d0, d1, dropped))

print("totals:", tot)
print("per-file (top_before, top_after, deep_before, deep_after, dropped):")
for r in per_file:
    print("  ", r)
