"""P0.3 synthetic tests: DST offsets, decision/exec windows, trading-day stepping,
closed-market intervals, and sessions from synthetic bars (short day, TAL, missing day)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from tsegold.calendar import (
    closed_market_intervals,
    decision_ts,
    exec_window,
    local_to_utc,
    trading_days_ahead,
    trading_days_from_sessions,
    utc_to_local,
)
from tsegold.config import load_config

CFG = load_config(Path(__file__).resolve().parents[1] / "configs" / "default.yaml")


def _offset_hours(ts: dt.datetime) -> float:
    return utc_to_local(ts).utcoffset().total_seconds() / 3600


def test_summer_2021_is_utc_plus_4_30() -> None:
    ts = local_to_utc(dt.datetime(2021, 7, 1, 12, 0))
    assert _offset_hours(ts) == pytest.approx(4.5)


def test_summer_2023_is_utc_plus_3_30() -> None:
    ts = local_to_utc(dt.datetime(2023, 7, 1, 12, 0))
    assert _offset_hours(ts) == pytest.approx(3.5)


def test_decision_ts_is_0830_tehran_in_utc() -> None:
    # 2026-10-18 is a Sunday; Tehran is UTC+3:30, so 08:30 local = 05:00 UTC.
    assert decision_ts(dt.date(2026, 10, 18), CFG) == dt.datetime(2026, 10, 18, 5, 0, tzinfo=dt.UTC)


def test_exec_window_spans_first_75_minutes_from_open() -> None:
    row = {"open_ts_utc": dt.datetime(2026, 10, 18, 5, 30, tzinfo=dt.UTC)}
    start, end = exec_window(row, CFG)
    assert start == dt.datetime(2026, 10, 18, 5, 30, tzinfo=dt.UTC)
    assert end == dt.datetime(2026, 10, 18, 6, 45, tzinfo=dt.UTC)  # 10:15 Tehran


def test_exec_window_rejects_null_open() -> None:
    with pytest.raises(ValueError):
        exec_window({"open_ts_utc": None}, CFG)


def test_trading_days_ahead_skips_thu_fri_and_closures() -> None:
    # Sat 17, Sun 18, Mon 19 trade; Tue 20 closed (not in list); Wed 21 trades.
    days = [
        dt.date(2026, 10, 17),
        dt.date(2026, 10, 18),
        dt.date(2026, 10, 19),
        dt.date(2026, 10, 21),
    ]
    assert trading_days_ahead(days, dt.date(2026, 10, 18), 1) == dt.date(2026, 10, 19)
    assert trading_days_ahead(days, dt.date(2026, 10, 19), 1) == dt.date(2026, 10, 21)
    assert trading_days_ahead(days, dt.date(2026, 10, 17), 3) == dt.date(2026, 10, 21)


def test_trading_days_from_sessions_excludes_closed_and_weekend_gaps() -> None:
    sess = pl.DataFrame(
        {
            "session_date": [dt.date(2026, 10, 17), dt.date(2026, 10, 18), dt.date(2026, 10, 19)],
            "is_trading_day": [True, False, True],
        }
    )
    assert trading_days_from_sessions(sess) == [dt.date(2026, 10, 17), dt.date(2026, 10, 19)]


def _sess_row(day: dt.date, open_h: int, close_h: int, trading: bool = True) -> dict:
    base = dt.datetime.combine(day, dt.time(0, 0))
    o = local_to_utc(base.replace(hour=open_h))
    c = local_to_utc(base.replace(hour=close_h))
    return {
        "session_date": day,
        "is_trading_day": trading,
        "open_ts_utc": o if trading else None,
        "close_ts_utc": c if trading else None,
    }


def test_closed_market_intervals_between_trading_sessions() -> None:
    rows = [
        _sess_row(dt.date(2026, 10, 17), 9, 13),  # Sat trades
        _sess_row(dt.date(2026, 10, 18), 9, 13, trading=False),  # Sun closed
        _sess_row(dt.date(2026, 10, 19), 9, 13),  # Mon trades
    ]
    sess = pl.DataFrame(rows)
    intervals = closed_market_intervals(sess)
    assert len(intervals) == 1
    start, end = intervals[0]
    assert start == local_to_utc(dt.datetime(2026, 10, 17, 13, 0))
    assert end == local_to_utc(dt.datetime(2026, 10, 19, 9, 0))
    assert start < end


def test_closed_market_intervals_empty_when_next_open_not_after_close() -> None:
    # Overlapping or back-to-back sessions (next open not after previous close) have no gap.
    sess = pl.DataFrame(
        [
            {
                "session_date": dt.date(2026, 10, 17),
                "is_trading_day": True,
                "open_ts_utc": local_to_utc(dt.datetime(2026, 10, 17, 9, 0)),
                "close_ts_utc": local_to_utc(dt.datetime(2026, 10, 17, 13, 0)),
            },
            {
                "session_date": dt.date(2026, 10, 18),
                "is_trading_day": True,
                "open_ts_utc": local_to_utc(dt.datetime(2026, 10, 17, 12, 30)),
                "close_ts_utc": local_to_utc(dt.datetime(2026, 10, 18, 13, 0)),
            },
        ]
    )
    assert closed_market_intervals(sess) == []


def test_sessions_short_day_tal_and_missing_day_from_synthetic_bars() -> None:
    """Build sessions from synthetic bars: Sat is a short day ending 12:00, Sun has
    TAL bars (12:45), Mon has no bars at all (missing). Built with the real builder."""
    from tsegold.calendar import build_sessions

    rows = []
    for i in range(3):  # Sat short day 09:00..11:45 starts
        rows.append(("A", dt.datetime(2026, 10, 17, 9, 0) + dt.timedelta(minutes=5 * i), 100.0))
    rows.append(("A", dt.datetime(2026, 10, 17, 11, 45), 100.0))
    for h_m in [(9, 0), (12, 45)]:  # Sun: continuous + TAL
        rows.append(("A", dt.datetime(2026, 10, 18, *h_m), 100.0))
    bars = pl.DataFrame(
        {
            "Symbol": [r[0] for r in rows],
            "DateTime": [r[1] for r in rows],
            "Volume": [r[2] for r in rows],
        }
    )
    sess = build_sessions(bars, n_symbols=1, min_symbols_share=0.5)
    sat = sess.filter(pl.col("session_date") == dt.date(2026, 10, 17)).row(0, named=True)
    assert sat["open_local"] == dt.time(9, 0)
    assert sat["close_local"] == dt.time(11, 45)
    assert sat["is_trading_day"] is True
    sun = sess.filter(pl.col("session_date") == dt.date(2026, 10, 18)).row(0, named=True)
    assert sun["close_local"] == dt.time(12, 45)
    mon = sess.filter(pl.col("session_date") == dt.date(2026, 10, 19))
    # Monday has no bars, so it is absent from the traded-day rows and must not be guessed.
    assert mon.height == 0 or mon["status"][0] == "missing_or_closed"
