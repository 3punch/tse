"""phase16_diag2.py — level ordering + helper smoke tests (read-only)."""
import sys
import traceback
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src" / "models"))
from phase16_common import RAW_L2, l2_snapshot_frame, tape_frame  # noqa: E402


def level_order(sym, day):
    d = pd.read_parquet(RAW_L2 / f"{sym}_{day}.parquet")
    sz = d.groupby("hEven").size()
    g5 = sz[sz == 5].index
    sub = d[d.hEven.isin(g5)].sort_values(["hEven", "number"])
    bad_b = bad_a = 0
    for _, g in sub.groupby("hEven"):
        g = g.sort_values("number")
        bp, ap = g.pMeDem.values, g.pMeOf.values
        bad_b += int(not all(bp[i] >= bp[i + 1] for i in range(4)))
        bad_a += int(not all(ap[i] <= ap[i + 1] for i in range(4)))
    print(f"[{sym} {day}] complete-dumps={len(g5)} bid-desc-viol={bad_b} "
          f"ask-asc-viol={bad_a}")
    # exact dup rows vs same (hEven,number) different values
    dd = d.duplicated(keep=False)
    print(f"  exact-dup-rows={int(d.duplicated().sum())} "
          f"dup(hEven,number)={int(d.duplicated(['hEven','number']).sum())}")


def helper_smoke(sym, day):
    try:
        W = l2_snapshot_frame(sym, day)
        print(f"  l2_snapshot_frame({sym},{day}) OK -> {W.shape} "
              f"NaN%={W.isna().mean().mean():.3f}")
    except Exception:
        print(f"  l2_snapshot_frame({sym},{day}) FAILED:")
        traceback.print_exc(limit=3)
    try:
        T = tape_frame(sym, day)
        print(f"  tape_frame({sym},{day}) OK -> {T.shape}")
    except Exception:
        print(f"  tape_frame({sym},{day}) FAILED:")
        traceback.print_exc(limit=3)


if __name__ == "__main__":
    for sym, day in [("فملی", "20240312"), ("خودرو", "20220315"),
                     ("فولاد", "20240611")]:
        level_order(sym, day)
        helper_smoke(sym, day)
