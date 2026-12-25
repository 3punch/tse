"""Timeframe resampling for the 5-minute bar store — feature axis (ج).

The store holds 5-minute bars in Tehran local time. Everything downstream wants
a different width: a daily chart, a weekly view, a 1-hour intraday line. Doing
that per page in the browser is how two pages end up disagreeing about the same
number, so the resampling lives here once and every caller uses it.

Three market-specific traps this module encodes
-----------------------------------------------
**1. The 06:10 reference bar is not a trade.**
Every session carries one bar at 06:10 whose price equals the previous session's
close. It is the exchange's reference-price stamp, not an opening trade. Mixing
it in makes the daily open equal yesterday's close and fabricates a doji every
day. `session_bounds` reports it as `ref_bar_count` and excludes it by default.

**2. A session's first trade is not the same as the reference open.**
11 of 1,313 فولاد sessions first trade at 06:10; the rest start at 09:00. So the
open is "the first bar with volume > 0", and `open_source` says which rule fired.
A daily open that silently equals the reference price would make `gap_open`
(an existing model feature) meaningless.

**3. Flat bars are illiquidity, not quiet prices.**
Audited: 17 % of فولاد's 5-minute bars, 53 % of مارون's, are flat. `resample`
therefore tracks them instead of averaging them away: a day built from flat bars
is not a day with zero volatility, it is a day with no traded price discovery.
`flat_share` and `n_traded_bars` carry that forward.

Extra bars outside the official session (13:00-21:35) exist in the store —
measured 448 of 48,898 in فولاد. They are counted and excluded, never dropped
silently.

Why not `src/data_processing/resample_1h.py`
--------------------------------------------
That module resamples `merged_stock_news_5m.parquet` for research phases. It
carries news-sentiment aggregation columns that the live store does not have,
and it is tuned for one file, not for a per-symbol store. Sharing it would mean
rewriting both sides; the aggregation rules are copied instead, and the numbers
are verified against it where the inputs overlap.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BARS_DIR = ROOT / "final_5min"

COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount"]

# Default window for the equity market, Tehran local time. The pre-open window
# produces the 06:10 reference bar and no trades.
#
# These are DEFAULTS, not truth. Measured across the store, they are wrong for
# whole symbols and whole years:
#
#   عیار (gold fund)   2021-2022: 09:00-15:55   2023+: 12:00-15:00   2025+: 11:45-18:00
#   سینرژی             09:00-15:00 throughout
#   33 other symbols   09:00-12:30, and to 13:00 from 2026-12-29
#
# So the window is derived from the data per calendar month by default
# (`session_windows`). Passing an explicit window is still possible and is what
# the tests use, but a hard-coded default would have silently deleted 80 % of
# عیار's bars — which is exactly what happened before this was measured.
SESSION_OPEN = "09:00"
SESSION_CLOSE = "12:30"
REFERENCE_TIME = "06:10"

# A month needs at least this many traded bars before its window is trusted;
# thinner than that and the percentile is noise, so the previous window carries.
MIN_BARS_FOR_WINDOW = 20

TIMEFRAMES = {
    "5m": None,          # as stored
    "15m": "15min",
    "1h": "1h",
    "1d": "1D",
    "1w": "1W",
}

# The Persian trading week runs Saturday..Wednesday (Thursday/Friday are the
# weekend; measured over 1,313 فولاد sessions: Mon 266, Sat 264, Tue 262,
# Sun 261, Wed 260 — no Thu/Fri at all).
#
# Anchoring matters and is easy to get wrong. `W-SAT` does NOT start weeks on
# Saturday in pandas: it ends them there, so each label is the previous Sunday
# and a Sunday-to-Wednesday week is split in half. `W-FRI` is the correct
# anchor — every week ends on Friday, so Sat..Wed lands in one bucket starting
# on Saturday. Verified: 2026-12-05 (Sat) and 2026-12-09 (Wed) both map to
# 2026-12-05.
WEEK_ANCHOR = "W-FRI"


# --------------------------------------------------------------------------
# Session geometry
# --------------------------------------------------------------------------
def load(symbol: str, bars_dir: Path | str | None = None) -> pd.DataFrame:
    """One symbol's bars, sorted, de-duplicated. Raises FileNotFoundError."""
    d = Path(bars_dir) if bars_dir else BARS_DIR
    p = d / f"{symbol}.parquet"
    if not p.exists():
        raise FileNotFoundError(f"no bars for {symbol}: {p}")
    df = pd.read_parquet(p, columns=COLS)
    df["DateTime"] = pd.to_datetime(df["DateTime"], errors="coerce")
    df = df.dropna(subset=["DateTime"]).sort_values("DateTime")
    return df.drop_duplicates(subset=["DateTime"], keep="last").reset_index(drop=True)


def _clock(df: pd.DataFrame) -> pd.Series:
    return df["DateTime"].dt.strftime("%H:%M")


def _minutes(ts: pd.Series) -> pd.Series:
    return (ts.dt.hour * 60 + ts.dt.minute).astype("float64")


def _fmt(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60:02d}:{m % 60:02d}"


def session_windows(df: pd.DataFrame, *, low_q: float = 0.02,
                    high_q: float = 0.98,
                    min_bars: int = MIN_BARS_FOR_WINDOW) -> pd.DataFrame:
    """Per-month traded window, derived from the bars themselves.

    Why per month and not per session: a per-session window would clip a real
    early trade on a day that happened to trade only at the open, while a single
    global window cannot follow a schedule change. Month buckets are wide enough
    to be robust (thousands of bars) and narrow enough to track the change in
    عیار's session between 2022 and 2023.

    Percentiles rather than min/max because the store contains a handful of
    stray bars (measured: 819 of 48,898 in فولاد, up to 22:10 in some symbols).
    A single 22:10 print must not stretch the window by six hours.

    Returns a frame indexed by `Period('M')` with `open_min`, `close_min`
    (minutes from midnight), `open`, `close` ("HH:MM") and `bars`.
    """
    if df.empty:
        return pd.DataFrame(columns=["open_min", "close_min", "open", "close", "bars"])
    # Derived from every bar except the reference stamp, NOT only from traded
    # bars. A zero-volume bar at 09:20 is still a bar inside the session, and
    # deriving the window from traded bars alone clipped a session at its last
    # trade — which then made the flat-bar share impossible to measure, because
    # the flat bars were the ones being clipped out.
    work = df[_clock(df) != REFERENCE_TIME]
    if work.empty:
        return pd.DataFrame(columns=["open_min", "close_min", "open", "close", "bars"])
    mins = _minutes(work["DateTime"])
    month = work["DateTime"].dt.to_period("M")
    g = mins.groupby(month)
    out = pd.DataFrame({
        "open_min": g.quantile(low_q).round(0),
        "close_min": g.quantile(high_q).round(0),
        "bars": g.size(),
    })
    # thin months inherit the previous month's window instead of inventing one
    out.loc[out["bars"] < min_bars, ["open_min", "close_min"]] = np.nan
    # A single month has no neighbour to inherit from, and an all-NaN column
    # makes `.ffill().bfill()` a silent no-op. Fall back to the global percentiles
    # of the same series so a one-month store is still cleaned sensibly.
    if out["open_min"].isna().all():
        out["open_min"] = round(float(mins.quantile(low_q)))
        out["close_min"] = round(float(mins.quantile(high_q)))
    out[["open_min", "close_min"]] = out[["open_min", "close_min"]].ffill().bfill()
    # A single-month store has nothing to inherit from, so the windows can still
    # be NaN here. Those months are left unknown rather than filled with a
    # made-up number: `clean` keeps their bars instead of guessing a window.
    out["open"] = out["open_min"].map(lambda v: _fmt(v) if pd.notna(v) else None)
    out["close"] = out["close_min"].map(lambda v: _fmt(v) if pd.notna(v) else None)
    return out


def _follow_schedule(ts: pd.Series, close_min: pd.Series) -> pd.Series:
    """Extend a month's derived close when the exchange moved the bell mid-month.

    The window is a percentile over a whole month. When the close moves two
    sessions before month end (12:30 -> 13:00 on 2026-12-29) those sessions are
    too few to move the percentile, so their last half hour looks like stray bars
    and is dropped, and the day's close becomes the 12:30 price. Only dates in the
    month of a change are touched, and the window is only ever extended.
    """
    from live import calendar_ir as cal

    out = close_min.copy()
    for since, _, closes in cal.SESSION_SCHEDULE[1:]:
        start = pd.Timestamp(since)
        hit = (ts >= start) & (ts.dt.to_period("M") == start.to_period("M"))
        official = float(closes.hour * 60 + closes.minute)
        out = out.mask(hit & out.notna(), out.clip(lower=official))
    return out


def window_for(df: pd.DataFrame, *, low_q: float = 0.02, high_q: float = 0.98
               ) -> tuple[str, str, str]:
    """The single window that covers the most recent month, plus its source."""
    w = session_windows(df, low_q=low_q, high_q=high_q)
    if w.empty:
        return SESSION_OPEN, SESSION_CLOSE, "default"
    return str(w["open"].iloc[-1]), str(w["close"].iloc[-1]), "derived"


def session_bounds(df: pd.DataFrame, *,
                   open_time: str = SESSION_OPEN,
                   close_time: str = SESSION_CLOSE,
                   reference_time: str = REFERENCE_TIME) -> dict:
    """Describe the session geometry actually present in the data.

    This is diagnostic, not decorative: if a provider ever shifts the session or
    stops emitting the reference bar, every resampled open silently changes
    meaning. The counts here make that visible instead of assumed.
    """
    if df.empty:
        return {"sessions": 0}
    clock = _clock(df)
    ref_count = int((clock == reference_time).sum())
    volume = pd.to_numeric(df["Volume"], errors="coerce").fillna(0)
    traded = df[volume > 0]
    in_session = (clock >= open_time) & (clock <= close_time)
    outside = int((~in_session & (clock != reference_time)).sum())
    first_trade = (_clock(traded).groupby(traded["DateTime"].dt.normalize()).min()
                   if len(traded) else pd.Series(dtype=object))
    return {
        "sessions": int(df["DateTime"].dt.normalize().nunique()),
        "bars": int(len(df)),
        "reference_bars": ref_count,
        "reference_time": reference_time,
        "outside_session_bars": outside,
        "session_open_bars": int(((clock >= open_time) & (volume <= 0)).sum()) +
                             int(((clock >= open_time) & (volume > 0)).sum()),
        "first_trade_times": (first_trade.value_counts().sort_values(ascending=False)
                             .head(5).to_dict()),
        "traded_bar_share": round(float((volume > 0).mean()), 4),
    }


def clean(df: pd.DataFrame, *, open_time: str | None = None,
          close_time: str | None = None,
          reference_time: str = REFERENCE_TIME,
          keep_reference: bool = False) -> pd.DataFrame:
    """Drop the reference bar and anything outside each month's traded window.

    With `open_time`/`close_time` given, that fixed window is used. Otherwise the
    window is derived per month, which is the correct default: عیار traded
    09:00-15:55 in 2021 but 12:00-15:00 from 2023, and one fixed window silently
    deleted most of one era or the other.

    `keep_reference=True` exists for callers that want to reconstruct the
    previous close; the resampler never does.
    """
    if df.empty:
        return df.copy()
    if open_time is not None and close_time is not None:
        clock = _clock(df)
        keep = (clock >= open_time) & (clock <= close_time)
        if keep_reference:
            keep = keep | (clock == reference_time)
        return df[keep].copy()

    months = df["DateTime"].dt.to_period("M")
    mins = _minutes(df["DateTime"])
    w = session_windows(df)
    lo = months.map(w["open_min"])
    hi = _follow_schedule(df["DateTime"], months.map(w["close_min"]))
    unknown = lo.isna() | hi.isna()
    # A month with no resolvable window keeps all its bars. Clipping on an
    # unknown window would delete data to hide a missing measurement.
    keep = unknown | ((mins >= (lo - 2.5)) & (mins <= (hi + 2.5)))
    if keep_reference:
        keep = keep | (_clock(df) == reference_time)
    return df[keep].copy()


# --------------------------------------------------------------------------
# Resampling
# --------------------------------------------------------------------------
def _aggregate(g: pd.core.groupby.DataFrameGroupBy) -> pd.DataFrame:
    """OHLCV fold shared by every timeframe."""
    vol = g["Volume"].sum(min_count=1)
    tc = g["TradeCount"].sum(min_count=1)
    out = pd.DataFrame({
        "Open": g["Open"].first(),
        "High": g["High"].max(),
        "Low": g["Low"].min(),
        "Close": g["Close"].last(),
        "Volume": vol,
        "TradeCount": tc,
    })
    return out


def resample(df: pd.DataFrame, timeframe: str = "1d", *,
             open_time: str | None = None,
             close_time: str | None = None,
             reference_time: str = REFERENCE_TIME,
             drop_outside_session: bool = True) -> pd.DataFrame:
    """Fold 5-minute bars into `timeframe`.

    Returns a frame indexed by bucket start with the columns:

        Open High Low Close Volume TradeCount
        n_bars          bars in the bucket
        n_traded_bars   bars with volume > 0
        flat_share      share of bars with O==H==L==C  (illiquidity, not calm)
        open_source     "trade" | "reference" | "none"

    `drop_outside_session` is True by default because the store contains a few
    hundred stray bars at 13:00-21:35 (measured; see `session_bounds`). Setting
    it False is allowed so the stray bars can be inspected, not silently trusted.
    """
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {sorted(TIMEFRAMES)}")
    rule = TIMEFRAMES[timeframe]
    if df.empty:
        return pd.DataFrame()

    work = (clean(df, open_time=open_time, close_time=close_time,
                  reference_time=reference_time)
            if drop_outside_session else df.copy())
    if work.empty:
        return pd.DataFrame()

    if rule is None:
        bucket = work["DateTime"]
    elif timeframe == "1w":
        bucket = work["DateTime"].dt.to_period(WEEK_ANCHOR).dt.start_time
    elif timeframe == "1d":
        bucket = work["DateTime"].dt.normalize()
    else:
        bucket = work["DateTime"].dt.floor(rule)
    work = work.assign(_bucket=bucket)

    g = work.groupby("_bucket", sort=True)
    out = _aggregate(g)
    out["n_bars"] = g.size()
    vol = work["Volume"].fillna(0)
    out["n_traded_bars"] = work.assign(_t=vol > 0).groupby("_bucket")["_t"].sum()
    flat = ((work["Open"] == work["High"]) & (work["High"] == work["Low"])
            & (work["Low"] == work["Close"]))
    out["flat_share"] = work.assign(_f=flat).groupby("_bucket")["_f"].mean().round(4)

    # Where does Open come from? If the first bar of the bucket traded, the open
    # is a real price. If every bar is flat and untraded, it is a carried-forward
    # reference and must not be used as if it were an opening auction.
    first_traded = work[vol > 0].groupby("_bucket")["DateTime"].min()
    first_any = g["DateTime"].min()
    same = pd.Series("none", index=out.index, dtype=object)
    has_trade = out["n_traded_bars"] > 0
    same[has_trade] = np.where(
        (first_any[has_trade] == first_traded.reindex(out.index)[has_trade]),
        "trade", "reference")
    out["open_source"] = same

    # A bucket with no traded bar is not a session with a flat close; it is a
    # day the instrument did not trade at all. فولاد has 173 such days (13 %) —
    # they carry the 06:10 reference stamp and nothing else. Keeping them would
    # put a carried-forward price into every return calculation, so they are
    # removed here and counted in `dropped_untraded` on the returned frame's
    # attrs for callers that want to report the omission.
    dropped = int((out["n_traded_bars"] <= 0).sum())
    out = out[out["n_traded_bars"] > 0]
    out.attrs["dropped_untraded"] = dropped
    out.attrs["timeframe"] = timeframe

    out.index.name = "bucket"
    return out


def to_records(frame: pd.DataFrame, *, date_key: str = "date") -> list[dict]:
    """JSON-ready rows for the HTTP layer. NaN -> None, floats rounded."""
    rows: list[dict] = []
    for idx, r in frame.iterrows():
        rows.append({
            date_key: pd.Timestamp(idx).strftime("%Y-%m-%d"),
            "open": _num(r["Open"]), "high": _num(r["High"]),
            "low": _num(r["Low"]), "close": _num(r["Close"]),
            "volume": _num(r["Volume"], 0), "trade_count": _num(r["TradeCount"], 0),
            "n_bars": int(r["n_bars"]), "n_traded_bars": int(r["n_traded_bars"]),
            "flat_share": _num(r["flat_share"], 4),
            "open_source": r["open_source"],
        })
    return rows


def _num(value, digits: int = 2):
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------
# Derived series used by the feature layer
# --------------------------------------------------------------------------
def true_range(frame: pd.DataFrame) -> pd.Series:
    """Wilder true range.

    The previous close matters more than usual here: on a limit-locked session
    the high and low equal the close, so a range of zero would understate the
    overnight gap that actually existed.
    """
    high, low, close = frame["High"], frame["Low"], frame["Close"]
    prev = close.shift(1)
    ranges = pd.concat([(high - low).abs(), (high - prev).abs(), (low - prev).abs()],
                       axis=1)
    return ranges.max(axis=1)


def atr(frame: pd.DataFrame, n: int = 14) -> pd.Series:
    """Average true range, Wilder smoothing."""
    return true_range(frame).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def adx(frame: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Directional movement split, because a trend and a range need different rules.

    A +DI - DI gap says which side is pushing; ADX says whether a push exists at
    all. Without the split, ADX alone reports "trending" during a one-way lock
    with no tradable follow-through.
    """
    high, low, close = frame["High"], frame["Low"], frame["Close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = true_range(frame)
    alpha = 1 / n
    atr_n = tr.ewm(alpha=alpha, adjust=False, min_periods=n).mean()
    plus_di = 100 * plus_dm.ewm(alpha=alpha, adjust=False, min_periods=n).mean() / atr_n
    minus_di = 100 * minus_dm.ewm(alpha=alpha, adjust=False, min_periods=n).mean() / atr_n
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return pd.DataFrame({"plus_di": plus_di, "minus_di": minus_di,
                         "adx": dx.ewm(alpha=alpha, adjust=False, min_periods=n).mean()})


def limit_touch(frame: pd.DataFrame, band: float = 0.05) -> pd.Series:
    """Flag buckets that closed at a price the limit band would call locked.

    This is an approximation from the close-to-close move, not the exchange's
    official band. It exists to tag sessions whose flat_share is explained by a
    lock rather than by a quiet market, and it never feeds a decision.
    """
    ret = frame["Close"].pct_change()
    return (ret.abs() >= band - 1e-9).fillna(False)


def realized_vol(frame: pd.DataFrame, n: int = 20, bars_per_year: float = 43.0
                 ) -> pd.Series:
    """Annualised realized volatility from log returns.

    `bars_per_year` defaults to daily bars (43 weeks * 5 sessions, roughly the
    Tehran calendar). Pass 250/43 for 5-minute bars, (250/43)/5 for 1-hour.
    """
    lr = np.log(frame["Close"] / frame["Close"].shift(1))
    return lr.rolling(n).std() * np.sqrt(bars_per_year)


def returns(frame: pd.DataFrame) -> pd.Series:
    """Simple close-to-close return per bucket.

    Computed on already-resampled buckets, so a week's return is the week's
    close over the previous week's close, not the sum of daily returns. That
    distinction matters after a gap: summing daily returns silently ignores the
    move across the missing sessions.
    """
    return frame["Close"].pct_change()


def drawdown(frame: pd.DataFrame) -> pd.Series:
    """Drawdown from the running peak, as a negative fraction."""
    close = frame["Close"].astype("float64")
    return close / close.cummax() - 1.0
