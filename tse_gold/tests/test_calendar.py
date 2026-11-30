"""Tests for P0.3 calendar.py. Written before the implementation (G7)."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from tsegold.calendar import (
    TEHRAN,
    build_sessions,
    local_to_utc,
    session_date_of,
    trading_days_ahead,
    utc_to_local,
)


def test_tehran_offset_summer_2021_is_plus_0430() -> None:
    # Iran observed DST until 2022: summer 2021 is UTC+04:30.
    ts = dt.datetime(2021, 7, 1, 12, 0, tzinfo=ZoneInfo("UTC"))
    assert utc_to_local(ts).utcoffset() == dt.timedelta(hours=4, minutes=30)


def test_tehran_offset_summer_2023_is_plus_0330() -> None:
    # DST dropped in 2022: summer 2023 is UTC+03:30.
    ts = dt.datetime(2023, 7, 1, 12, 0, tzinfo=ZoneInfo("UTC"))
    assert utc_to_local(ts).utcoffset() == dt.timedelta(hours=3, minutes=30)


def test_local_to_utc_round_trip() -> None:
    naive = dt.datetime(2026, 10, 19, 9, 0)
    utc = local_to_utc(naive)
    assert utc.tzinfo is not None
    assert utc_to_local(utc).replace(tzinfo=None) == naive


def test_session_date_uses_tehran_local_date() -> None:
    # 23:30 UTC on 2026-10-18 is 03:00 Tehran on 2026-10-19 (+03:30 in autumn).
    ts = dt.datetime(2026, 10, 18, 23, 30, tzinfo=ZoneInfo("UTC"))
    assert session_date_of(ts) == dt.date(2026, 10, 19)


def _bars(rows: list[tuple[str, str, int]]) -> pl.DataFrame:
    """rows: (symbol, 'YYYY-MM-DD HH:MM:SS' naive Tehran local, volume)."""
    return pl.DataFrame(
        {
            "Symbol": [r[0] for r in rows],
            "DateTime": [dt.datetime.fromisoformat(r[1]) for r in rows],
            "Volume": [r[2] for r in rows],
        }
    ).with_columns(pl.col("DateTime").cast(pl.Datetime("ns")))


def test_build_sessions_open_close_from_traded_bars() -> None:
    bars = _bars(
        [
            ("A", "2026-10-18 06:35:00", 0),  # pre-open print, zero volume: ignored
            ("A", "2026-10-18 09:00:00", 100),
            ("A", "2026-10-18 12:25:00", 100),
            ("A", "2026-10-18 12:30:00", 100),
            ("B", "2026-10-18 09:00:00", 50),
            ("B", "2026-10-18 12:30:00", 50),
        ]
    )
    s = build_sessions(bars, n_symbols=2, min_symbols_share=0.5)
    row = s.row(0, named=True)
    assert row["session_date"] == dt.date(2026, 10, 18)
    assert row["open_local"] == dt.time(9, 0)
    assert row["close_local"] == dt.time(12, 30)
    assert row["is_trading_day"] is True
    assert row["source"] == "data"


def test_build_sessions_flags_missing_weekday_without_guessing() -> None:
    # 2026-10-21 is a Wednesday. No bars that day, so it must be reported, not dropped.
    bars = _bars(
        [
            ("A", "2026-10-20 09:00:00", 100),
            ("A", "2026-10-20 12:30:00", 100),
            ("A", "2026-10-22 09:00:00", 100),
            ("A", "2026-10-22 12:30:00", 100),
        ]
    )
    s = build_sessions(bars, n_symbols=1, min_symbols_share=0.5)
    by_date = {r["session_date"]: r for r in s.iter_rows(named=True)}
    gap = by_date[dt.date(2026, 10, 21)]
    assert gap["is_trading_day"] is False
    assert gap["status"] == "missing_or_closed"


def test_build_sessions_shortened_day_kept_as_data() -> None:
    bars = _bars(
        [
            ("A", "2026-05-20 09:00:00", 100),
            ("A", "2026-05-20 13:30:00", 100),
        ]
    )
    s = build_sessions(bars, n_symbols=1, min_symbols_share=0.5)
    row = s.row(0, named=True)
    assert row["close_local"] == dt.time(13, 30)


def test_trading_days_ahead_skips_closures() -> None:
    # Sessions Sat 17, Sun 18, Mon 19, Tue 20 (Tue 20 is a closure: absent).
    days = [
        dt.date(2026, 10, 17),
        dt.date(2026, 10, 18),
        dt.date(2026, 10, 19),
        dt.date(2026, 10, 21),
    ]
    assert trading_days_ahead(days, dt.date(2026, 10, 18), 1) == dt.date(2026, 10, 19)
    assert trading_days_ahead(days, dt.date(2026, 10, 18), 2) == dt.date(2026, 10, 21)


def test_trading_days_ahead_out_of_range_raises() -> None:
    days = [dt.date(2026, 10, 17), dt.date(2026, 10, 18)]
    with pytest.raises(IndexError):
        trading_days_ahead(days, dt.date(2026, 10, 18), 1)


def test_tehran_constant_is_zoneinfo() -> None:
    assert TEHRAN == ZoneInfo("Asia/Tehran")
