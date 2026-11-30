"""(A) Inspect ask-order-violation episodes: raw events around them.
(B) Inspect sync-failing cells: L2 event gap timeline vs tape."""
import sys
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")


def sec(h):
    h = h.astype("int64")
    return ((h // 10000) * 3600 + (h // 100 % 100) * 60 + h % 100)


def hms(s):
    return f"{int(s)//3600:02d}:{int(s)%3600//60:02d}:{int(s)%60:02d}"


# --- (A) violation episodes
CASE = "فملی_20241217"
d = pd.read_parquet(f".cache/phase16/raw_l2/{CASE}.parquet")
d["ts"] = pd.to_datetime(d.hEven.astype("int64").astype(str).str.zfill(6),
                         format="%H%M%S")
ask = d[d.pMeOf > 0]
aa = {}
for lvl in range(1, 6):
    s = ask[ask.number == lvl].set_index("ts").pMeOf
    aa[lvl] = s.groupby(level=0).last()
idx = aa[1].index
for lvl in range(2, 6):
    idx = idx.union(aa[lvl].index)
A = pd.DataFrame({i: aa[i].reindex(idx) for i in range(1, 6)}).sort_index().ffill()
viol = ((A[1] > A[2]) | (A[2] > A[3]) | (A[3] > A[4]) | (A[4] > A[5])).fillna(False)
ev = viol[viol].index
print(f"== (A) {CASE}: {len(ev)} violation seconds; first episodes:")
shown = 0
for t0 in ev:
    if shown >= 3:
        break
    # find contiguous group start
    loc = ev.get_loc(t0)
    if loc > 0 and (t0 - ev[loc - 1]) <= pd.Timedelta(seconds=2):
        continue
    shown += 1
    w = A.loc[t0 - pd.Timedelta(seconds=3): t0 + pd.Timedelta(seconds=3)]
    print(f" -- around {t0.time()}:")
    print(w.to_string())
    raw = d[(d.ts >= t0 - pd.Timedelta(seconds=3)) &
            (d.ts <= t0 + pd.Timedelta(seconds=3)) &
            (d.pMeOf > 0)].sort_values(["ts", "number"])
    print("   raw ask rows:")
    print(raw[["hEven", "refID", "number", "pMeOf", "qTitMeOf"]].to_string(index=False))

# --- (B) sync failing cells
print()
for sym, day in [("وبملت", "20230613"), ("خودرو", "20240611"),
                 ("وبملت", "20240611"), ("فولاد", "20240611")]:
    l2 = pd.read_parquet(f".cache/phase16/raw_l2/{sym}_{day}.parquet")
    tp = pd.read_parquet(f".cache/phase16/raw_tape/{sym}_{day}.parquet")
    l2s = pd.Series(sec(l2.hEven).unique()).sort_values().reset_index(drop=True)
    tps = pd.Series(sec(tp.hEven).unique()).sort_values().reset_index(drop=True)
    # gaps in L2 seconds > 60s during session
    g = l2s.diff()
    gaps = [(int(l2s.iloc[i - 1]), int(l2s.iloc[i]), int(g.iloc[i]))
            for i in range(1, len(l2s)) if g.iloc[i] > 60]
    tape_after = int((tps > l2s.max()).sum())
    print(f"== {sym}_{day}: l2_secs={len(l2s)} [{hms(l2s.min())}-{hms(l2s.max())}] "
          f"tape_secs={len(tps)} [{hms(tps.min())}-{hms(tps.max())}]")
    print(f"   l2 gaps>60s: {[(hms(a), hms(b), f'{c}s') for a, b, c in gaps]}")
    print(f"   tape seconds after l2 end: {tape_after}")
    # how many tape trades land in the big gaps
    ingap = 0
    for a, b, _ in gaps:
        ingap += int(((tps > a) & (tps < b)).sum())
    print(f"   tape prints inside l2 gaps: {ingap} / {len(tp)}")
