"""Tests for premium construction.

The two properties that matter:
  * no look-ahead — premium at t must not depend on anything after t
  * segment isolation — the rolling median must not span a discontinuity
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.ime_tradability.premium import (build_premium, premium_by_segment,
                                             segment_ids)


def _series(n: int = 120, start: str = "2024-01-01") -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="D")


def test_no_lookahead():
    """Changing prices after t must leave premium at and before t untouched."""
    idx = _series(120)
    close = pd.Series(np.linspace(100, 110, 120), index=idx)
    ref = pd.Series(np.linspace(50, 55, 120), index=idx)

    p1 = build_premium(close, ref)

    close2 = close.copy()
    close2.iloc[60:] *= 5.0          # violently change everything from t=60 on
    p2 = build_premium(close2, ref)

    # premium[0..59] must be bit-identical: their inputs are entirely in the past
    assert np.allclose(p1.iloc[:60].to_numpy(), p2.iloc[:60].to_numpy(),
                       equal_nan=True), "premium changed when only the future changed"
    # and the change must be visible after t=60, otherwise the test proves nothing
    assert not np.allclose(p1.iloc[60:].to_numpy(), p2.iloc[60:].to_numpy(),
                           equal_nan=True)


def test_scale_cancels_a_constant_factor():
    """A fund unit is k grams of gold; k must divide out of the normalisation."""
    idx = _series(120)
    close = pd.Series(np.linspace(100, 110, 120) * (1 + 0.01 * np.sin(np.arange(120))), index=idx)
    ref = pd.Series(np.linspace(50, 55, 120), index=idx)

    p1 = build_premium(close, ref)
    p2 = build_premium(close * 3.7, ref)
    assert np.allclose(p1.to_numpy(), p2.to_numpy(), equal_nan=True), \
        "premium is not invariant to a constant rescaling of the fund price"


def test_segments_isolated_across_a_hole():
    """A 5-month gap must cut the series, or the median mixes two price regimes.

    Comparing a single index does not work: the whole-series median is
    contaminated only where the old segment still outnumbers the new one in the
    window (t < 229 here), and that is exactly the region where the per-segment
    premium is still inside its 30-row warm-up. So the comparison is made over
    the whole second segment instead.
    """
    idx1 = pd.date_range("2024-01-01", periods=200, freq="D")
    idx2 = pd.date_range("2024-12-01", periods=100, freq="D")
    idx = idx1.append(idx2)

    # ratio = 2 before the gap, 20 after it
    close = pd.Series(np.r_[np.full(200, 100.0), np.full(100, 1000.0)], index=idx)
    ref = pd.Series(np.full(300, 50.0), index=idx)

    p_seg, seg = premium_by_segment(close, ref)
    p_whole = build_premium(close, ref)

    assert seg.nunique() == 2, "the gap did not create two segments"
    second = seg == 1
    assert p_seg[second].notna().sum() > 50, "not enough valid per-segment values to judge"
    assert np.nanmax(np.abs(p_seg[second].to_numpy())) < 1e-9, \
        "per-segment premium is not ~0 throughout the second segment"
    assert np.nanmax(np.abs(p_whole[second].to_numpy())) > 0.5, \
        "the whole-series version shows no contamination; the test is vacuous"


def test_forced_split_at_ticker_switch():
    """A contiguous series can still need a cut (ticker change)."""
    idx = _series(120)
    dates = pd.Series(idx)
    seg = segment_ids(dates, forced=[idx[60]])
    assert seg.nunique() == 2
    assert seg.iloc[59] != seg.iloc[60]


def test_first_valid_premium_needs_the_scale_window():
    """With min_periods=30 the first premium lands at index 31, not index 1."""
    idx = _series(80)
    close = pd.Series(np.linspace(100, 105, 80), index=idx)
    ref = pd.Series(np.linspace(50, 52, 80), index=idx)
    p = build_premium(close, ref, scale_window=60, min_periods=30)
    first = int(np.argmax(np.isfinite(p.to_numpy())))
    assert first == 31, f"first valid premium at {first}, expected 31"
