"""Second-by-second dump of a conflicting zero-ask block."""
import sys
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CASE, ST, EN = "وبملت_20241217", 33960, 34010
CASE2, ST2, EN2 = "فملی_20241217", 33750, 33790


def sec(h):
    h = h.astype("int64")
    return ((h // 10000) * 3600 + (h // 100 % 100) * 60 + h % 100)


def hms(s):
    return f"{s//3600:02d}:{s%3600//60:02d}:{s%60:02d}"


for case, st, en in [(CASE, ST, EN), (CASE2, ST2, EN2)]:
    l2 = pd.read_parquet(f".cache/phase16/raw_l2/{case}.parquet")
    tape = pd.read_parquet(f".cache/phase16/raw_tape/{case}.parquet")
    l2["s"] = sec(l2.hEven)
    tape["s"] = sec(tape.hEven)
    print(f"===== {case} {hms(st)}..{hms(en)}")
    d = l2[(l2.s >= st) & (l2.s <= en)].sort_values(["s", "refID", "number"])
    for s, g in d.groupby("s"):
        for ev, ge in g.groupby("refID"):
            bids = ge[ge.pMeDem > 0]
            asks = ge[ge.pMeOf > 0]
            b = sorted(zip(ge[ge.pMeDem > 0].number, ge[ge.pMeDem > 0].pMeDem))
            a = sorted(zip(ge[ge.pMeOf > 0].number, ge[ge.pMeOf > 0].pMeOf))
            tp = tape[tape.s == s]
            pr = sorted(zip(tp.pTran, tp.qTitTran))
            print(f" {hms(s)} ev={ev} n={len(ge)} "
                  f"bid={b} ask={a} n_ask0={int((ge.pMeOf<=0).sum())} "
                  f"tape={pr}")
    print()
