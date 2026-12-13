"""Small range-query structures for genuinely dynamic sequences.

Not a replacement for pandas: this project's historical work is vectorised
batch work over tens of thousands of bars, where `rolling` in C wins. These
structures are for the other case — a sequence that is updated one item at a
time while min/max/sum over arbitrary ranges is queried repeatedly.

Both classes are deterministic, dependency-free and use 1-based external
indices so an empty range is unambiguous.
"""

from __future__ import annotations

from typing import Callable, Iterable


class Fenwick:
    """Point update + prefix sum in O(log n)."""

    def __init__(self, values: Iterable[float] = ()) -> None:
        vals = [float(v) for v in values]
        self.n = len(vals)
        self._vals = [0.0] * self.n
        self._tree = [0.0] * (self.n + 1)
        for i, v in enumerate(vals, 1):
            self.add(i, v)

    def add(self, i: int, delta: float) -> None:
        if not 1 <= i <= self.n:
            raise IndexError(i)
        self._vals[i - 1] += delta
        while i <= self.n:
            self._tree[i] += delta
            i += i & -i

    def set(self, i: int, value: float) -> None:
        """Set 1-based position `i` to an absolute `value`."""
        if not 1 <= i <= self.n:
            raise IndexError(i)
        self.add(i, float(value) - self._vals[i - 1])

    def prefix(self, i: int) -> float:
        if i < 0 or i > self.n:
            raise IndexError(i)
        total = 0.0
        while i > 0:
            total += self._tree[i]
            i -= i & -i
        return total

    def range_sum(self, lo: int, hi: int) -> float:
        """Inclusive 1-based range."""
        if lo > hi:
            return 0.0
        return self.prefix(hi) - self.prefix(lo - 1)


class SegmentTree:
    """Point update + range query in O(log n) for min, max or sum.

    Uses iterative layout (2n leaves), so building is O(n) and no recursion
    depth limit is involved. `reduce` must be associative.
    """

    def __init__(self, values: Iterable[float], *,
                 reduce: Callable[[float, float], float],
                 identity: float) -> None:
        vals = [float(v) for v in values]
        self.n = len(vals)
        self._reduce = reduce
        self._identity = identity
        self._tree = [identity] * (2 * self.n)
        for i, v in enumerate(vals):
            self._tree[self.n + i] = v
        for i in range(self.n - 1, 0, -1):
            self._tree[i] = reduce(self._tree[2 * i], self._tree[2 * i + 1])

    def set(self, i: int, value: float) -> None:
        """Set 1-based position `i` to an absolute `value`."""
        if not 1 <= i <= self.n:
            raise IndexError(i)
        p = self.n + i - 1
        self._tree[p] = float(value)
        p //= 2
        while p:
            self._tree[p] = self._reduce(self._tree[2 * p],
                                         self._tree[2 * p + 1])
            p //= 2

    def query(self, lo: int, hi: int) -> float:
        """Inclusive 1-based range; identity for an empty range."""
        if lo > hi:
            return self._identity
        if not (1 <= lo <= hi <= self.n):
            raise IndexError((lo, hi))
        l, r = self.n + lo - 1, self.n + hi
        left = right = self._identity
        while l < r:
            if l & 1:
                left = self._reduce(left, self._tree[l])
                l += 1
            if r & 1:
                r -= 1
                right = self._reduce(self._tree[r], right)
            l //= 2
            r //= 2
        return self._reduce(left, right)

    @classmethod
    def minimum(cls, values: Iterable[float]) -> "SegmentTree":
        return cls(values, reduce=min, identity=float("inf"))

    @classmethod
    def maximum(cls, values: Iterable[float]) -> "SegmentTree":
        return cls(values, reduce=max, identity=float("-inf"))

    @classmethod
    def summation(cls, values: Iterable[float]) -> "SegmentTree":
        return cls(values, reduce=lambda a, b: a + b, identity=0.0)
