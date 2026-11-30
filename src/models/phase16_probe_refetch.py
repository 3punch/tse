"""Diagnostic: refetch 2 failing cells in-memory, compare vs stored parquet.
Distinguishes source-archive hole vs crawl-time truncation. No files written."""
import sys
import time

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "src/models")
from phase16_common import OB_URL, PILOT, TR_URL, fetch_json

CELLS = [("وبملت", "20230613"), ("خودرو", "20240611")]


def hhmmss(h):
    h = int(h)
    return f"{h//10000:02d}:{h//100%100:02d}:{h%100:02d}"


for sym, day in CELLS:
    idx = PILOT[sym]
    d = fetch_json(OB_URL.format(idx=idx, date=day))
    rows = d.get("bestLimitsHistory", []) or []
    stored = pd.read_parquet(f".cache/phase16/raw_l2/{sym}_{day}.parquet")
    print(f"{sym}_{day} L2: refetch={len(rows)} stored={len(stored)}")
    if rows:
        hs = sorted({int(r["hEven"]) for r in rows})
        hs0 = sorted({int(h) for h in stored.hEven})
        print(f"   refetch hEven {hhmmss(hs[0])}..{hhmmss(hs[-1])} "
              f"({len(hs)} secs) | stored {hhmmss(hs0[0])}..{hhmmss(hs0[-1])} "
              f"({len(hs0)} secs)")
        # afternoon coverage on refetch
        aft = [h for h in hs if h >= 130000]
        print(f"   refetch afternoon secs>=13:00: {len(aft)}")
    time.sleep(3)
    d = fetch_json(TR_URL.format(idx=idx, date=day))
    trows = d.get("tradeHistory", []) or []
    stored_t = pd.read_parquet(f".cache/phase16/raw_tape/{sym}_{day}.parquet")
    print(f"{sym}_{day} TAPE: refetch={len(trows)} stored={len(stored_t)}")
    if trows:
        hs = sorted({int(r["hEven"]) for r in trows})
        hs0 = sorted({int(h) for h in stored_t.hEven})
        print(f"   refetch {hhmmss(hs[0])}..{hhmmss(hs[-1])} | stored "
              f"{hhmmss(hs0[0])}..{hhmmss(hs0[-1])}")
        aft = [h for h in hs if h >= 130000]
        print(f"   refetch afternoon trades: {len(aft)}")
    time.sleep(3)
