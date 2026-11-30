"""Event-simulation reconstruction with stale-level repair.

Semantics: process events (ts, refID) ascending; apply nonzero side values
(zero = side unchanged); after each event, repair ordering contradictions by
dropping the position whose last archived value is OLDER (state = None until
its next archived record). Positions updated within the same event are
self-consistent (raw single-refID dumps: 0 violations over 31,798 dumps).
Measure residual in-session top/deep violations + strict cross.
"""
import glob
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CORE = [(90000, 123000), (130000, 150000)]
SENT = pd.Timestamp.min


def simulate(d):
    d = d.sort_values(["ts", "refID", "number"])
    state = {"b": {i: (np.nan, SENT) for i in range(1, 6)},
             "a": {i: (np.nan, SENT) for i in range(1, 6)}}
    evs = []
    drops = {"b": 0, "a": 0, "eq": 0}
    for t, g in d.groupby("ts", sort=True):
        # apply rows grouped by refID ascending (rows already sorted)
        for _, ref in g.groupby("refID", sort=True):
            for _, row in ref.iterrows():
                lvl = int(row.number)
                if row.pMeDem > 0 and row.qTitMeDem > 0:
                    state["b"][lvl] = (float(row.pMeDem), t)
                if row.pMeOf > 0 and row.qTitMeOf > 0:
                    state["a"][lvl] = (float(row.pMeOf), t)
            # repair ordering after each event
            for side, desc in (("b", True), ("a", False)):
                st = state[side]
                for i in (1, 2, 3, 4):
                    vi, ti = st[i]
                    vj, tj = st[i + 1]
                    if np.isnan(vi) or np.isnan(vj):
                        continue
                    bad = (vi < vj) if desc else (vi > vj)
                    if not bad:
                        continue
                    if ti < tj:
                        st[i] = (np.nan, t)      # i older -> drop i
                        drops[side] += 1
                    elif tj < ti:
                        st[i + 1] = (np.nan, t)  # j older -> drop j
                        drops[side] += 1
                    else:
                        drops["eq"] += 1         # same-event contradiction
        evs.append((t, {k: v[0] for k, v in state["b"].items()},
                    {k: v[0] for k, v in state["a"].items()}))
    cols = {}
    for side, pfx in (("b", "bp"), ("a", "ap")):
        for lvl in range(1, 6):
            cols[f"{pfx}{lvl}"] = [e[1 if side == "b" else 2][lvl]
                                   for e in evs]
    W = pd.DataFrame(cols, index=[e[0] for e in evs])
    W = W[~W.index.duplicated(keep="last")].sort_index()
    # state persists between events: reindex on event seconds only is fine
    # for violation measurement (violations appear at event instants) but
    # for per-second frames forward-fill (NaN = invalid state persists)
    return W, drops


tot = dict(top=0, deep=0, cross=0, rows=0, drop_b=0, drop_a=0, drop_eq=0)
per_file = []
for path in sorted(glob.glob(".cache/phase16/raw_l2/*.parquet")):
    name = path.split("\\")[-1].split(".")[0]
    d = pd.read_parquet(path)
    d["ts"] = pd.to_datetime(d.hEven.astype(str).str.zfill(6),
                             format="%H%M%S", errors="coerce")
    d = d.dropna(subset=["ts"]).drop_duplicates(
        subset=[c for c in d.columns if c != "ts"], keep="last")
    W, dr = simulate(d)
    # per-second frame: ffill state (NaN = dropped -> must persist, but a
    # drop is followed by no value until next record, and ffill would
    # resurrect; drops emit NaN at event ts — emulate persistence by
    # ffilling only up to drop... here we measure AT EVENT INSTANTS which
    # is where violations can exist; second-grid adds no new information
    hh = pd.Series((W.index.hour * 10000 + W.index.minute * 100 +
                    W.index.second).to_numpy(), index=W.index)
    core = (hh.between(*CORE[0]) | hh.between(*CORE[1])).to_numpy()
    Wi = W[core]
    top = int(((Wi.bp1 < Wi.bp2) | (Wi.ap1 > Wi.ap2)).fillna(False).sum())
    deep = int(((Wi.bp2 < Wi.bp3) | (Wi.bp3 < Wi.bp4) | (Wi.bp4 < Wi.bp5) |
                (Wi.ap2 > Wi.ap3) | (Wi.ap3 > Wi.ap4) | (Wi.ap4 > Wi.ap5))
               .fillna(False).sum())
    cross = int(((Wi.bp1 > Wi.ap1) & Wi.bp1.notna() & Wi.ap1.notna()).sum())
    tot["top"] += top
    tot["deep"] += deep
    tot["cross"] += cross
    tot["rows"] += int(len(Wi))
    tot["drop_b"] += dr["b"]
    tot["drop_a"] += dr["a"]
    tot["drop_eq"] += dr["eq"]
    if top or deep or dr["b"] or dr["a"] or dr["eq"]:
        per_file.append((name, top, deep, cross, dr))

print("totals:", tot)
for r in per_file:
    print("  ", r)
