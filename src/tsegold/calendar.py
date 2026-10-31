"""Calendar utilities (P0.3) — BLUEPRINT.md §2, §7.1–7.2, §8.1.

local_to_utc / utc_to_local: Asia/Tehran via zoneinfo + tzdata
session_date_of, jalali/gregorian conversion, build_sessions,
decision_ts, exec_window, trading_days_ahead, closed_market_intervals.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import jdatetime
import pandas as pd

from .contracts import get_contract, validate_table

__all__ = [
    "build_sessions",
    "closed_market_intervals",
    "decision_ts",
    "exec_window",
    "gregorian_to_jalali",
    "jalali_to_gregorian",
    "local_to_utc",
    "session_date_of",
    "trading_days_ahead",
    "utc_to_local",
]


def _tehran_tz() -> ZoneInfo:
    """Asia/Tehran tz-database handle; handles pre-2022 DST (G2)."""
    return ZoneInfo("Asia/Tehran")


def local_to_utc(dt: datetime) -> datetime:
    """Tehran wall time -> tz-aware UTC instant.

    Naive input is Tehran local time (G2); tz-aware input is taken as an
    absolute instant.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tehran_tz())
    return dt.astimezone(UTC)


def utc_to_local(ts: datetime) -> datetime:
    """UTC instant -> Tehran wall time (tz-aware); naive input read as UTC."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(_tehran_tz())


def session_date_of(ts_utc: datetime) -> date:
    """Tehran-local calendar date of a UTC instant (the `session_date` key)."""
    return utc_to_local(ts_utc).date()


def jalali_to_gregorian(y: int, m: int, d: int) -> tuple[int, int, int]:
    """Jalali (y, m, d) -> Gregorian (y, m, d); raises ValueError if invalid."""
    g = jdatetime.date(y, m, d).togregorian()
    return (g.year, g.month, g.day)


def gregorian_to_jalali(d: date) -> tuple[int, int, int]:
    """Gregorian date (or datetime / pd.Timestamp) -> Jalali (y, m, d)."""
    if isinstance(d, datetime):  # covers pd.Timestamp, a datetime subclass
        d = d.date()
    j = jdatetime.date.fromgregorian(date=d)
    return (j.year, j.month, j.day)


_BAR = timedelta(minutes=5)

_SESSION_COLUMNS = [
    "session_date",
    "is_trading_day",
    "preopen_ts_utc",
    "open_ts_utc",
    "close_ts_utc",
    "tal_start_ts_utc",
    "tal_end_ts_utc",
    "n_bars_expected",
    "band_pct_default",
    "source",
]


def _empty_sessions() -> pd.DataFrame:
    """Contract-shaped empty `sessions` table."""
    return pd.DataFrame({
        "session_date": pd.Series(dtype=object),
        "is_trading_day": pd.Series(dtype=bool),
        "preopen_ts_utc": pd.Series(dtype="datetime64[us, UTC]"),
        "open_ts_utc": pd.Series(dtype="datetime64[us, UTC]"),
        "close_ts_utc": pd.Series(dtype="datetime64[us, UTC]"),
        "tal_start_ts_utc": pd.Series(dtype="datetime64[us, UTC]"),
        "tal_end_ts_utc": pd.Series(dtype="datetime64[us, UTC]"),
        "n_bars_expected": pd.Series(dtype="int16"),
        "band_pct_default": pd.Series(dtype="float32"),
        "source": pd.Series(dtype=object),
    })


def _local_instant(d: date, hhmm: str, tz: ZoneInfo) -> datetime:
    """Wall-clock `hhmm` on Gregorian date `d` in `tz`, as a UTC instant."""
    return datetime.combine(d, time.fromisoformat(hhmm), tzinfo=tz).astimezone(UTC)


def _n_bars(start: datetime, end: datetime) -> int:
    """Expected count of 5-minute bars covering [start, end]."""
    seconds = (pd.Timestamp(end) - pd.Timestamp(start)).total_seconds()
    return int(seconds // _BAR.total_seconds())


def build_sessions(bars_5m: pd.DataFrame, cfg) -> pd.DataFrame:
    """Derive the section 7.2 `sessions` table from 5-minute bars (section 8.1).

    Every calendar date between the first and last bar date gets a row:
    dates where at least `calendar.min_symbols_for_trading_day` (a share of
    the universe) of the symbols have bars are trading days whose hours come
    from the bars; dates the data is silent about get `source: fallback`
    hours from `cfg.calendar.fallback_session` and `is_trading_day: false`.
    No date inside the range is silently dropped - the audit lists silent
    Sat-Wed dates as missing-or-closed without guessing which (G6, G13).
    Preopen always comes from config: the data cannot reveal it.

    Units: session_date is a Tehran-local Gregorian date; all *_ts_utc are
    UTC instants; n_bars_expected counts 5-minute bars per symbol over the
    whole session (continuous + TAL); band_pct_default is a fraction
    (0.03 = +/- 3%).
    """
    if bars_5m.empty:
        out = _empty_sessions()
        validate_table(out, get_contract("sessions"), "sessions")
        return out
    if "ts_utc" not in bars_5m.columns or "symbol" not in bars_5m.columns:
        raise ValueError("bars_5m must provide 'ts_utc' and 'symbol' columns")

    tz = _tehran_tz()
    ts = pd.to_datetime(bars_5m["ts_utc"], utc=True)
    if "is_tal" in bars_5m.columns:
        is_tal = bars_5m["is_tal"].fillna(False).astype(bool)
    else:
        is_tal = pd.Series(False, index=bars_5m.index)
    work = pd.DataFrame({"symbol": bars_5m["symbol"], "ts": ts, "is_tal": is_tal})
    work["session_date"] = work["ts"].dt.tz_convert(tz).dt.date

    by_date = dict(tuple(work.groupby("session_date", sort=True)))
    all_dates = list(by_date)
    d_min, d_max = all_dates[0], all_dates[-1]
    n_symbols = int(work["symbol"].nunique())
    required = max(1, math.ceil(cfg.calendar.min_symbols_for_trading_day * n_symbols))
    fs = cfg.calendar.fallback_session
    band_pct = float(cfg.tse.band_pct_default)

    rows = []
    d = d_min
    while d <= d_max:
        preopen_ts = _local_instant(d, fs.preopen, tz)
        sub = by_date.get(d)
        if sub is None:
            open_ts = _local_instant(d, fs.open, tz)
            close_ts = _local_instant(d, fs.close, tz)
            tal_start_ts: datetime | None = None
            tal_end_ts: datetime | None = None
            n_bars = _n_bars(open_ts, close_ts)
            is_td = False
            source = "fallback"
        else:
            cont = sub[~sub["is_tal"]]
            tal = sub[sub["is_tal"]]
            base = cont if not cont.empty else sub
            open_ts = base["ts"].min() - _BAR
            if tal.empty:
                tal_start_ts = tal_end_ts = None
                close_ts = base["ts"].max()
            else:
                tal_start_ts = tal["ts"].min() - _BAR
                tal_end_ts = tal["ts"].max()
                # continuous trading ends where the closing phase begins
                close_ts = tal_start_ts if not cont.empty else sub["ts"].max()
            n_bars = _n_bars(open_ts, tal_end_ts if tal_end_ts else close_ts)
            is_td = bool(sub["symbol"].nunique() >= required)
            source = "data"
        rows.append({
            "session_date": d,
            "is_trading_day": is_td,
            "preopen_ts_utc": preopen_ts,
            "open_ts_utc": open_ts,
            "close_ts_utc": close_ts,
            "tal_start_ts_utc": tal_start_ts,
            "tal_end_ts_utc": tal_end_ts,
            "n_bars_expected": n_bars,
            "band_pct_default": band_pct,
            "source": source,
        })
        d += timedelta(days=1)

    out = pd.DataFrame(rows)
    for col in (
        "preopen_ts_utc",
        "open_ts_utc",
        "close_ts_utc",
        "tal_start_ts_utc",
        "tal_end_ts_utc",
    ):
        out[col] = pd.to_datetime(out[col], utc=True)
    out["is_trading_day"] = out["is_trading_day"].astype(bool)
    out["n_bars_expected"] = out["n_bars_expected"].astype("int16")
    out["band_pct_default"] = out["band_pct_default"].astype("float32")
    out = out[_SESSION_COLUMNS].sort_values("session_date", kind="mergesort")
    out = out.reset_index(drop=True)
    validate_table(out, get_contract("sessions"), "sessions")
    return out


def decision_ts(session_date: date, cfg) -> datetime:
    """UTC instant of the pre-open decision on `session_date` (section 8.1).

    The decision may read only records with `available_at <= t_D` (G1).
    """
    hh, mm = (int(x) for x in cfg.decision.decision_time_local.split(":"))
    local = datetime.combine(session_date, time(hh, mm), tzinfo=_tehran_tz())
    return local.astimezone(UTC)


def exec_window(session_row, cfg) -> tuple[datetime, datetime]:
    """Execution window `[open_D, open_D + exec_window_minutes]` (section 8.1).

    Orders are sliced across the 5-minute bars of this UTC interval.
    """
    start = session_row["open_ts_utc"]
    if getattr(start, "tzinfo", None) is None:
        start = start.replace(tzinfo=UTC)
    return start, start + timedelta(minutes=cfg.decision.exec_window_minutes)


def trading_days_ahead(sessions: pd.DataFrame, D: date, h: int) -> list[date]:
    """The next `h` trading session dates strictly after `D`, ascending.

    Horizons `h` count trading sessions, so Thursday, Friday and configured
    closures never advance the label clock (section 8.3).
    """
    trading = sessions[sessions["is_trading_day"].astype(bool)]
    out: list[date] = []
    for d in sorted(trading["session_date"]):
        if d > D:
            out.append(d)
            if len(out) >= h:
                break
    return out


def closed_market_intervals(
    sessions: pd.DataFrame,
) -> list[tuple[datetime, datetime]]:
    """`(close_i, open_{i+1})` gaps between consecutive trading sessions.

    Covers overnight, weekend and closure gaps: inside these intervals the
    market is closed and only `available_at`-stamped records accumulate
    (G1). Rows without open/close (or non-trading rows) are skipped, so a
    silent Wednesday-to-Sunday gap comes out as one interval.
    """
    trading = sessions[sessions["is_trading_day"].astype(bool)]
    trading = trading.sort_values("session_date", kind="mergesort")
    trading = trading.dropna(subset=["open_ts_utc", "close_ts_utc"])
    opens = trading["open_ts_utc"].tolist()
    closes = trading["close_ts_utc"].tolist()
    out: list[tuple[datetime, datetime]] = []
    for i in range(len(opens) - 1):
        if closes[i] < opens[i + 1]:
            out.append((closes[i], opens[i + 1]))
    return out