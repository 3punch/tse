"""phase16_diag.py — schema/structure diagnostics for pilot raw files (read-only)."""
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src" / "models"))
from phase16_common import RAW_L2, RAW_TP  # noqa: E402


def l2_diag(sym, day):
    d = pd.read_parquet(RAW_L2 / f"{sym}_{day}.parquet")
    d["ts"] = pd.to_datetime(day + " " + d.hEven.astype(str).str.zfill(6),
                             format="%Y%m%d %H%M%S")
    d = d.sort_values("ts").reset_index(drop=True)
    sz = d.groupby("ts").size()
    single = sz[sz == 1].index
    ss = d[d.ts.isin(single)]
    evs = d.groupby("ts")["number"].apply(lambda s: frozenset(s))
    seen, stal = {}, []
    for ts, lv in evs.items():
        for l in lv:
            seen[l] = ts
        if len(seen) == 5:
            stal.append(max((ts - seen[l]).total_seconds()
                            for l in (1, 2, 3, 4, 5)))
    st = pd.Series(stal)
    gaps = evs.index.to_series().diff().dt.total_seconds().dropna()
    print(f"[L2 {sym} {day}] rows={len(d)} events={len(evs)} "
          f"dup(ref,number)={int(d.duplicated(['refID','number']).sum())} "
          f"dup-rows={int(d.duplicated().sum())}")
    print(f"  rows/event dist: {sz.value_counts().sort_index().to_dict()}")
    print(f"  singleton-level dist: "
          f"{ss.number.value_counts().sort_index().to_dict()}")
    print(f"  staleness(s) med={st.median():.0f} p95={st.quantile(.95):.0f} "
          f"max={st.max():.0f} | event gaps(s) med={gaps.median():.0f} "
          f"p95={gaps.quantile(.95):.0f} max={gaps.max():.0f}")
    print(f"  hEven range {d.hEven.min()}..{d.hEven.max()} "
          f"hrs={sorted((d.hEven // 10000).unique().tolist())}")
    print(f"  neg qty/px: {(d[['qTitMeDem','qTitMeOf']] < 0).sum().sum()} / "
          f"{(d[['pMeDem','pMeOf']] <= 0).sum().sum()}")
    lvl = {}
    for n in range(1, 6):
        g = d[d.number == n]
        lvl[n] = (int(g.pMeDem.isna().sum()), int(g.pMeOf.isna().sum()),
                  int((g.pMeDem >= g.pMeOf).sum()))
    print(f"  per-level (nan_bid, nan_ask, bid>=ask rows): {lvl}")


def tape_diag(sym, day):
    d = pd.read_parquet(RAW_TP / f"{sym}_{day}.parquet")
    d["ts"] = pd.to_datetime(day + " " + d.hEven.astype(str).str.zfill(6),
                             format="%Y%m%d %H%M%S")
    d = d.sort_values(["ts", "nTran"]).reset_index(drop=True)
    seq = d.nTran
    gaps_n = int((seq.diff().dropna() > 1).sum())
    print(f"[TP {sym} {day}] rows={len(d)} dup_nTran={int(seq.duplicated().sum())} "
          f"nonmono_after_sort={int((seq.diff().dropna() < 0).sum())} "
          f"seq={seq.min()}..{seq.max()} seq-gaps>{1}: {gaps_n} "
          f"(missing={int(seq.max() - seq.min() + 1 - len(seq))})")
    print(f"  ts {d.ts.min().time()}..{d.ts.max().time()} "
          f"neg/zero qty={int((d.qTitTran <= 0).sum())} px<=0={int((d.pTran <= 0).sum())} "
          f"canceled={d.canceled.value_counts().to_dict()} "
          f"dup ts rows={int(d.ts.duplicated().sum())}")
    g = d.ts.diff().dt.total_seconds().dropna()
    print(f"  trade gaps(s) med={g.median():.0f} p95={g.quantile(.95):.0f} "
          f"max={g.max():.0f}")


if __name__ == "__main__":
    for sym, day in [("فملی", "20240312"), ("خودرو", "20220315"),
                     ("فولاد", "20240611")]:
        l2_diag(sym, day)
        tape_diag(sym, day)
