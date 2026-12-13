"""Range structures must match brute force under arbitrary updates."""

from __future__ import annotations

import random

from live.range_index import Fenwick, SegmentTree


def test_fenwick_matches_prefix_and_range_sums():
    vals = [3, -1, 4, 1, 5, -9, 2, 6]
    f = Fenwick(vals)
    for i in range(1, len(vals) + 1):
        assert f.prefix(i) == pytest_sum(vals[:i])
    for lo in range(1, len(vals) + 1):
        for hi in range(lo, len(vals) + 1):
            assert f.range_sum(lo, hi) == pytest_sum(vals[lo - 1:hi])
    assert f.range_sum(4, 2) == 0.0


def pytest_sum(xs):
    return sum(xs)


def test_fenwick_point_updates():
    f = Fenwick([1, 2, 3])
    f.add(2, 5)
    f.set(3, 10)
    assert f.range_sum(1, 3) == 18
    assert f.prefix(2) == 8


def test_segment_tree_min_max_sum_match_brute_force():
    random.seed(7)
    vals = [float(random.randint(-50, 50)) for _ in range(37)]
    st_min = SegmentTree.minimum(vals)
    st_max = SegmentTree.maximum(vals)
    st_sum = SegmentTree.summation(vals)
    for lo in range(1, len(vals) + 1):
        for hi in range(lo, len(vals) + 1):
            part = vals[lo - 1:hi]
            assert st_min.query(lo, hi) == min(part)
            assert st_max.query(lo, hi) == max(part)
            assert abs(st_sum.query(lo, hi) - sum(part)) < 1e-9


def test_segment_tree_point_updates_after_build():
    vals = [5.0, 2.0, 9.0, 1.0]
    st_min = SegmentTree.minimum(vals)
    st_max = SegmentTree.maximum(vals)
    st_sum = SegmentTree.summation(vals)
    st_min.set(2, 20.0)
    st_max.set(2, 20.0)
    st_sum.set(2, 20.0)
    assert st_min.query(1, 4) == 1.0
    assert st_max.query(1, 4) == 20.0
    assert st_sum.query(1, 4) == 35.0
    assert st_min.query(2, 2) == 20.0


def test_empty_and_bounds():
    f = Fenwick()
    assert f.range_sum(1, 0) == 0.0
    st = SegmentTree.minimum([])
    assert st.query(1, 0) == float("inf")
    for obj in (f, st):
        try:
            if isinstance(obj, Fenwick):
                obj.add(1, 1.0)
            else:
                obj.set(1, 1.0)
        except IndexError:
            pass
        else:
            raise AssertionError("expected IndexError for out-of-bounds index")
