"""Benchmark the optional range-query structures against pandas/numpy.

    python scripts/range_index_bench.py --n 50000 --queries 2000

These structures are NOT wired into the hot scoring path: that work is vectorised
batch work where pandas wins. They are for sequences updated one item at a time
and queried over arbitrary ranges.
"""

from __future__ import annotations

import argparse
import random
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT))

from live.range_index import Fenwick, SegmentTree  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="benchmark range-query structures")
    ap.add_argument("--n", type=int, default=50_000)
    ap.add_argument("--queries", type=int, default=2_000)
    a = ap.parse_args()

    random.seed(11)
    vals = [float(random.randint(0, 1000)) for _ in range(a.n)]
    queries = [(random.randint(1, a.n), random.randint(1, a.n))
               for _ in range(a.queries)]
    queries = [(min(x, y), max(x, y)) for x, y in queries]

    t = time.perf_counter()
    seg_min = SegmentTree.minimum(vals)
    build_seg = time.perf_counter() - t
    t = time.perf_counter()
    fenwick = Fenwick(vals)
    build_fw = time.perf_counter() - t

    s = pd.Series(vals)
    t = time.perf_counter()
    for lo, hi in queries:
        seg_min.query(lo, hi)
    q_seg = time.perf_counter() - t
    t = time.perf_counter()
    for lo, hi in queries:
        fenwick.range_sum(lo, hi)
    q_fw = time.perf_counter() - t
    t = time.perf_counter()
    for lo, hi in queries:
        s.iloc[lo - 1:hi].min()
    q_pd_min = time.perf_counter() - t
    t = time.perf_counter()
    for lo, hi in queries:
        s.iloc[lo - 1:hi].sum()
    q_pd_sum = time.perf_counter() - t

    print(f"n={a.n} queries={a.queries}")
    print(f"build: segment_tree={build_seg:.4f}s fenwick={build_fw:.4f}s")
    print(f"min query: segment_tree={q_seg:.4f}s pandas_iloc={q_pd_min:.4f}s "
          f"({q_pd_min / max(q_seg, 1e-9):.1f}x)")
    print(f"sum query: fenwick={q_fw:.4f}s pandas_iloc={q_pd_sum:.4f}s "
          f"({q_pd_sum / max(q_fw, 1e-9):.1f}x)")
    print("note: not wired into scoring/order-book; those are batch or 5-level.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
