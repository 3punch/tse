"""Calendar, timezone and sessions (BLUEPRINT §4 calendar.py, §7.2, §8.1).

Timezone: the bar `DateTime` column is naive Tehran local time (verified:
every symbol's first traded bar is at 09:00 local). Internally everything
is converted to UTC; local time is for I/O and session assignment only (G2).

Jalali conversion is NOT implemented here: `jdatetime` could not be
installed (SSL error on PyPI). It is a pending dependency.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping
from typing import Any
from zoneinfo import ZoneInfo

import polars as pl

TEHRAN = ZoneInfo("Asia/Tehran")
UTC = ZoneInfo("UTC")
# Saturday..Wednesday are the only trading weekdays on the TSE (BLUEPRINT §6).
# Python weekday(): Mon=0 .. Sun=6. Thu=3 and Fri=4 are never trading days.
TRADING_WEEKDAYS = frozenset({5, 6, 0, 1, 2})


def _tehran_tz() -> ZoneInfo:
    """Asia/Tehran handle under the name the ported modules call it.

    This copy names the same zone `TEHRAN`; `src/tsegold` exposes a
    `_tehran_tz()` helper. Both spellings are kept so a module copied between
    the two trees keeps working instead of failing on an import.
    """
    return TEHRAN


def local_to_utc(naive_local: dt.datetime) -> dt.datetime:
    """Interpret a naive datetime as Tehran local and return aware UTC."""
    if naive_local.tzinfo is not None:
        raise ValueError("local_to_utc expects a naive datetime (Tehran local)")
    return naive_local.replace(tzinfo=TEHRAN).astimezone(UTC)


def utc_to_local(ts_utc: dt.datetime) -> dt.datetime:
    """Convert an aware datetime to Tehran local (aware)."""
    if ts_utc.tzinfo is None:
        raise ValueError("utc_to_local expects an aware datetime")
    return ts_utc.astimezone(TEHRAN)


def session_date_of(ts_utc: dt.datetime) -> dt.date:
    """Gregorian Tehran-local date of an instant (session_date rule, §7)."""
    return utc_to_local(ts_utc).date()


def build_sessions(
    bars: pl.DataFrame,
    *,
    n_symbols: int,
    min_symbols_share: float,
) -> pl.DataFrame:
    """Derive per-date sessions from traded bars (§7.2, §8.1).

    `bars` needs columns Symbol, DateTime (naive Tehran local), Volume.
    Only traded bars (Volume > 0) define open and close. Zero-volume prints
    (for example the 06:xx pre-open prints in the real data) are ignored.

    A date is a trading day when at least `min_symbols_share` of the
    universe traded. Weekday dates with no traded bars are included with
    status='missing_or_closed' and is_trading_day=False. They are never
    dropped and never guessed (§8.1).
    """
    traded = bars.filter(pl.col("Volume") > 0).with_columns(
        pl.col("DateTime").dt.date().alias("session_date"),
        pl.col("DateTime").dt.time().alias("t"),
    )
    per_day = traded.group_by("session_date").agg(
        pl.col("t").min().alias("open_local"),
        pl.col("t").max().alias("close_local"),
        pl.col("Symbol").n_unique().alias("n_traded_symbols"),
    )
    min_needed = max(1, math.ceil(min_symbols_share * n_symbols))
    per_day = per_day.with_columns(
        (pl.col("n_traded_symbols") >= min_needed).alias("is_trading_day"),
        pl.lit("data").alias("source"),
        pl.lit("ok").alias("status"),
    )

    # Weekday gaps: Sat-Wed dates with no traded bars are reported, not dropped.
    if per_day.height:
        first, last = per_day["session_date"].min(), per_day["session_date"].max()
        span = pl.date_range(first, last, interval="1d", eager=True).to_list()
        seen = set(per_day["session_date"].to_list())
        gap_rows = [
            {
                "session_date": d,
                "open_local": None,
                "close_local": None,
                "n_traded_symbols": 0,
                "is_trading_day": False,
                "source": "data",
                "status": "missing_or_closed",
            }
            for d in span
            if d not in seen and d.weekday() in TRADING_WEEKDAYS
        ]
        if gap_rows:
            per_day = pl.concat(
                [per_day, pl.DataFrame(gap_rows, schema=per_day.schema)]
            )
    return per_day.sort("session_date")


def decision_ts(session_date: dt.date, cfg: Any) -> dt.datetime:
    """Decision time t_D: decision.decision_time_local on D, as aware UTC (§8.1)."""
    hh, mm = (int(x) for x in cfg.decision.decision_time_local.split(":"))
    return local_to_utc(dt.datetime.combine(session_date, dt.time(hh, mm)))


def exec_window(session_row: Mapping[str, Any], cfg: Any) -> tuple[dt.datetime, dt.datetime]:
    """Execution window W_D = [open_D, open_D + exec_window_minutes] (§8.1), UTC.

    `session_row` needs `open_ts_utc` (aware UTC). Null open raises: a closed
    session has no execution window and must not be silently assigned one.
    """
    open_ts = session_row.get("open_ts_utc")
    if open_ts is None:
        raise ValueError("exec_window requires an open_ts_utc (session is closed or missing)")
    return open_ts, open_ts + dt.timedelta(minutes=cfg.decision.exec_window_minutes)


def trading_days_from_sessions(sessions: pl.DataFrame) -> list[dt.date]:
    """Sorted list of session dates flagged is_trading_day (closures excluded)."""
    return sessions.filter(pl.col("is_trading_day"))["session_date"].sort().to_list()


def closed_market_intervals(sessions: pl.DataFrame) -> list[tuple[dt.datetime, dt.datetime]]:
    """Closed-market intervals between consecutive trading sessions (UTC).

    Each interval runs from the previous session's close_ts_utc to the next
    session's open_ts_utc. News arriving inside these intervals accumulates
    into the next decision (§7.6 tg_closed_accum). Consecutive trading days
    with no gap produce no interval.
    """
    tr = sessions.filter(pl.col("is_trading_day")).sort("session_date")
    rows = tr.select("close_ts_utc", "open_ts_utc").iter_rows()
    out: list[tuple[dt.datetime, dt.datetime]] = []
    prev_close: dt.datetime | None = None
    for close_ts, open_ts in rows:
        if prev_close is not None and open_ts > prev_close:
            out.append((prev_close, open_ts))
        prev_close = close_ts
    return out


def trading_days_ahead(
    trading_days: list[dt.date], day: dt.date, h: int
) -> dt.date:
    """The trading day h sessions after `day`, skipping closures.

    `trading_days` must be the sorted list of actual trading days. Raises
    IndexError when the list does not extend h sessions past `day`.
    """
    if h < 1:
        raise ValueError("h must be >= 1")
    idx = trading_days.index(day)
    target = idx + h
    if target >= len(trading_days):
        raise IndexError(f"only {len(trading_days) - idx - 1} sessions after {day}")
    return trading_days[target]
