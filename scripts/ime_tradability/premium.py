"""Premium construction for IME gold funds.

`build_premium` is supplied verbatim by the owner and is not modified. Everything
else here exists to make one thing true: **the rolling median must never span a
discontinuity.** The fund panel has an 84-day hole (2026-02-26 → 2026-05-19) and
one instrument (`rosegold` → `rosgold`) changes ticker mid-series. A 60-session
median computed across either boundary would average prices from two different
regimes and silently corrupt every premium that follows.

So the series is cut into segments first, and `build_premium` is called once per
segment.
"""

from __future__ import annotations

import pandas as pd

# Gap (calendar days) above which a new segment starts. Normal Sat–Wed session
# gaps are 1 day (within the week) and 3 days (Wed → Sat), so 7 is comfortably
# above any legitimate gap and far below the 84-day hole.
MAX_GAP_DAYS = 7


def build_premium(close: pd.Series, ref: pd.Series, ref_lag: int = 1,
                  scale_window: int = 60, min_periods: int = 30) -> pd.Series:
    """close, ref: indexed by SESSION date (Sat-Wed rows only), same index.
    Compute per contiguous segment (never across the 84-day hole or a
    ticker switch). Premium = deviation from the trailing price/ref ratio.
    The ratio is shifted 1 session, so today's price never enters its own norm."""
    ref_l = ref.shift(ref_lag)
    ratio = close / ref_l
    scale = ratio.rolling(scale_window, min_periods=min_periods).median().shift(1)
    return close / (ref_l * scale) - 1.0


def segment_ids(dates: pd.Series, max_gap_days: int = MAX_GAP_DAYS,
                forced: list[pd.Timestamp] | None = None) -> pd.Series:
    """Label each session with a segment number.

    A new segment begins when the calendar gap to the previous session exceeds
    `max_gap_days`, or when the session is at or after one of `forced` dates.

    `forced` exists for the rosegold/rosgold ticker switch: the two series are
    contiguous in time (2026-02-21 → 2026-02-22) so the gap test would not fire,
    but the price series changes source there and must not be mixed inside one
    rolling window.
    """
    d = pd.to_datetime(pd.Series(dates).reset_index(drop=True))
    seg = (d.diff().dt.days.abs() > max_gap_days).cumsum()
    if forced:
        for f in forced:
            seg = seg + (d >= pd.Timestamp(f)).astype(int)
    return pd.Series(seg.to_numpy(), index=dates.index)


def premium_by_segment(close: pd.Series, ref: pd.Series,
                       max_gap_days: int = MAX_GAP_DAYS,
                       forced: list[pd.Timestamp] | None = None,
                       **kw) -> tuple[pd.Series, pd.Series]:
    """Apply build_premium independently inside each segment.

    Returns (premium, segment) aligned to `close`.
    """
    close = close.sort_index()
    seg = segment_ids(close.index.to_series(), max_gap_days, forced)
    out = pd.Series(float("nan"), index=close.index, dtype="float64")
    for s in seg.unique():
        m = seg == s
        c = close[m]
        r = ref.reindex(c.index)
        out.loc[m] = build_premium(c, r, **kw)
    return out, seg


def premium_from_frame(df: pd.DataFrame, price_col: str = "close",
                       ref_col: str = "gerami",
                       forced: list[pd.Timestamp] | None = None,
                       **kw) -> pd.DataFrame:
    """Convenience wrapper for a single fund's frame (already one row per session)."""
    out = df.copy()
    prem, seg = premium_by_segment(out.set_index("date")[price_col],
                                   out.set_index("date")[ref_col],
                                   forced=forced, **kw)
    out = out.set_index("date")
    out["premium"] = prem
    out["segment"] = seg
    return out.reset_index()
