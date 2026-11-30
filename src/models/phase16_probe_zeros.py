"""Probe: are zero-ask windows in L2 a genuine limit-locked book (asks empty)
or missing ask data? Uses the tape as independent truth."""
import sys
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

CASES = ["شپنا_20250909", "خودرو_20250909", "شپنا_20241217",
         "فملی_20241217", "وبملت_20241217"]


def sec(h):
    h = h.astype("int64")
    return ((h // 10000) * 3600 + (h // 100 % 100) * 60 + h % 100)


for name in CASES:
    l2 = pd.read_parquet(f".cache/phase16/raw_l2/{name}.parquet")
    tape = pd.read_parquet(f".cache/phase16/raw_tape/{name}.parquet")
    l2["s"] = sec(l2.hEven)
    tape["s"] = sec(tape.hEven)

    # events with all-ask-zero vs normal
    askz = (l2.pMeOf <= 0) & (l2.qTitMeOf <= 0)
    per_ev = l2.groupby("hEven").agg(n=("number", "size"),
                                     n_askz=("pMeOf", lambda x: int((x <= 0).sum())),
                                     p_me_dem_max=("pMeDem", "max"))
    allz = per_ev[(per_ev.n_askz == per_ev.n)]
    some = per_ev[(per_ev.n_askz > 0) & (per_ev.n_askz < per_ev.n)]
    print(f"== {name}: events={len(per_ev)} all_ask_zero={len(allz)} "
          f"partial={len(some)}")

    # bid1 during all-ask-zero events: is it pinned (locked)?
    zrows = l2[askz]
    # per second snapshot bid1 = max pMeDem among nonzero bids
    bids = l2[l2.pMeDem > 0].groupby("s").pMeDem.max()
    zsecs = sorted(zrows.s.unique())
    # contiguous zero-ask second blocks
    blocks, st, prev = [], None, None
    for t in zsecs:
        if st is None:
            st = prev = t
        elif t - prev <= 2:
            prev = t
        else:
            blocks.append((st, prev))
            st = prev = t
    if st is not None:
        blocks.append((st, prev))
    blocks = [b for b in blocks if b[1] - b[0] >= 5]
    print(f"   zero-ask blocks>=5s: {len(blocks)}; longest: "
          f"{sorted((b[1]-b[0] for b in blocks), reverse=True)[:5]}")

    # for each long block: bid1 min/max, prints inside block, prints > bid1
    for st, en in sorted(blocks, key=lambda b: b[1] - b[0], reverse=True)[:3]:
        bb = bids[(bids.index >= st) & (bids.index <= en)]
        if bb.empty:
            print(f"   block {st}-{en}: no bid data")
            continue
        tp = tape[(tape.s >= st) & (tape.s <= en)]
        # last bid at block start
        bid_at = bids[bids.index <= st]
        b0 = float(bid_at.iloc[-1]) if len(bid_at) else float("nan")
        above = int((tp.pTran > bb.max()).sum()) if len(tp) else 0
        at_or_below = int((tp.pTran <= bb.max()).sum()) if len(tp) else 0
        print(f"   block {st:6d}-{en:6d} ({en-st:4d}s): bid1[{bb.min():.0f}.."
              f"{bb.max():.0f}] start={b0:.0f} prints={len(tp)} "
              f"prints>bidmax={above} prints<=bidmax={at_or_below} "
              f"prices={sorted(tp.pTran.unique().tolist())[:6]}")
