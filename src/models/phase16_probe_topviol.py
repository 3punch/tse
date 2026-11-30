"""Classify the 36 in-session top-of-book violations: within-second event
mixing (loader) vs genuine missing level updates (data)."""
import sys

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CORE = [(90000, 123000), (130000, 150000)]

for name in ["خودرو_20240312", "شپنا_20241217", "فولاد_20220913",
             "وبملت_20241217"]:
    d = pd.read_parquet(f".cache/phase16/raw_l2/{name}.parquet")
    d["ts"] = pd.to_datetime(d.hEven.astype(str).str.zfill(6),
                             format="%H%M%S", errors="coerce")
    ded = d.drop_duplicates(subset=[c for c in d.columns if c != "ts"],
                            keep="last")
    panels_b, panels_a = {}, {}
    for lvl in range(1, 6):
        g = (ded[ded.number == lvl].sort_values("ts")
             .drop_duplicates("ts", keep="last").set_index("ts"))
        panels_b[f"bp{lvl}"] = g.pMeDem.where(g.pMeDem > 0)
        panels_a[f"ap{lvl}"] = g.pMeOf.where(g.pMeOf > 0)
    B = pd.DataFrame(panels_b).sort_index().ffill()
    A = pd.DataFrame(panels_a).sort_index().ffill()
    hh = pd.Series((B.index.hour * 10000 + B.index.minute * 100 +
                    B.index.second).to_numpy(), index=B.index)
    core = (hh.between(*CORE[0]) | hh.between(*CORE[1])).to_numpy()
    Bi, Ai = B[core], A.reindex(B.index)[core]
    v = (Bi.bp1 < Bi.bp2) | (Ai.ap1 > Ai.ap2)
    viol = v[v].index
    print(f"== {name}: {len(viol)} top-viol seconds")
    for t0 in list(viol)[:4]:
        w = pd.concat([Bi.loc[t0 - pd.Timedelta(seconds=1):
                              t0 + pd.Timedelta(seconds=1)],
                       Ai.loc[t0 - pd.Timedelta(seconds=1):
                              t0 + pd.Timedelta(seconds=1)]], axis=1)
        print(f" -- {t0.time()}")
        print(w.to_string())
        raw = ded[(ded.ts >= t0 - pd.Timedelta(seconds=1)) &
                  (ded.ts <= t0 + pd.Timedelta(seconds=1))].sort_values(
            ["ts", "refID", "number"])
        print("   raw events:")
        print(raw[["hEven", "refID", "number", "pMeDem", "pMeOf",
                   "qTitMeDem", "qTitMeOf"]].to_string(index=False))
