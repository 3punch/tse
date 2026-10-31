"""Tests for calendar.py (P0.3). Written first per BLUEPRINT.md section 9.

Covers local_to_utc, utc_to_local, session_date_of, jalali_to_gregorian,
gregorian_to_jalali, build_sessions, decision_ts, exec_window,
trading_days_ahead and closed_market_intervals (BLUEPRINT.md sections 2,
7.1-7.2, 8.1).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pandas as pd
import pytest

from tsegold import calendar as C
from tsegold.config import Config
from tsegold.contracts import get_contract, validate_table


@pytest.fixture
def cfg():
    return Config.load()


# ---------------------------------------------------------------------------
# local_to_utc / utc_to_local -- Iran had DST until 2022 (G2)
# ---------------------------------------------------------------------------


def test_summer_2021_is_utc_plus_4h30():
    utc = C.local_to_utc(datetime(2021, 7, 15, 12, 0, 0))
    assert utc == datetime(2021, 7, 15, 7, 30, 0, tzinfo=UTC)


def test_summer_2023_is_utc_plus_3h30():
    utc = C.local_to_utc(datetime(2023, 7, 15, 12, 0, 0))
    assert utc == datetime(2023, 7, 15, 8, 30, 0, tzinfo=UTC)


def test_winter_is_utc_plus_3h30():
    utc = C.local_to_utc(datetime(2021, 1, 15, 12, 0, 0))
    assert utc == datetime(2021, 1, 15, 8, 30, 0, tzinfo=UTC)


def test_utc_to_local_round_trip():
    utc = datetime(2023, 7, 15, 8, 30, 0, tzinfo=UTC)
    local = C.utc_to_local(utc)
    assert (local.hour, local.minute) == (12, 0)
    assert C.local_to_utc(local) == utc


def test_utc_to_local_accepts_pandas_timestamp():
    local = C.utc_to_local(pd.Timestamp("2023-07-15 08:30:00+00:00"))
    assert (local.hour, local.minute) == (12, 0)


def test_session_date_of_evening_stays_same_date():
    assert C.session_date_of(datetime(2021, 7, 15, 15, 0, tzinfo=UTC)) == date(2021, 7, 15)


def test_session_date_of_after_midnight_is_next_date():
    # 20:31 UTC = 00:01 Tehran on the following day
    assert C.session_date_of(datetime(2023, 7, 15, 20, 31, tzinfo=UTC)) == date(2023, 7, 16)


# ---------------------------------------------------------------------------
# Jalali <-> Gregorian -- convert only at I/O edges (G2)
# ---------------------------------------------------------------------------


def test_jalali_anchor_non_leap_year():
    assert C.jalali_to_gregorian(1400, 1, 1) == (2021, 3, 21)
    assert C.gregorian_to_jalali(date(2021, 3, 21)) == (1400, 1, 1)


def test_esfand_29_is_last_day_of_non_leap_year():
    assert C.jalali_to_gregorian(1400, 12, 29) == (2022, 3, 20)
    assert C.gregorian_to_jalali(date(2022, 3, 20)) == (1400, 12, 29)


def test_esfand_30_exists_in_leap_year_1403():
    assert C.jalali_to_gregorian(1403, 12, 30) == (2025, 3, 20)
    assert C.gregorian_to_jalali(date(2025, 3, 20)) == (1403, 12, 30)


def test_esfand_30_rejected_in_non_leap_year_1401():
    with pytest.raises(ValueError):
        C.jalali_to_gregorian(1401, 12, 30)


@pytest.mark.parametrize("jy,is_leap", [(1400, False), (1401, False), (1403, True)])
def test_jalali_round_trip_every_day_of_year(jy, is_leap):
    """Round trip each day, including Esfand 29 and (in leap years) 30."""
    g = date(*C.jalali_to_gregorian(jy, 1, 1))
    end = date(*C.jalali_to_gregorian(jy, 12, 30 if is_leap else 29))
    while g <= end:
        j = C.gregorian_to_jalali(g)
        assert C.jalali_to_gregorian(*j) == (g.year, g.month, g.day)
        g += timedelta(days=1)


# ---------------------------------------------------------------------------
# build_sessions (sections 7.2, 8.1: calendar from data, fallback when silent)
# ---------------------------------------------------------------------------

BARS_COLS = ["symbol", "ts_utc", "open", "high", "low", "close", "volume",
             "trade_count", "available_at", "is_tal"]


def _make_bars_5m(symbols, session_date_tehran, open_h="09:00", close_h="12:30"):
    """Synthetic 5-min bars; ts_utc is the bar END time per section 7.1."""
    tz = C._tehran_tz()
    t0 = datetime.combine(session_date_tehran, time.fromisoformat(open_h), tzinfo=tz)
    t1 = datetime.combine(session_date_tehran, time.fromisoformat(close_h), tzinfo=tz)
    rows = []
    for sym in symbols:
        t = t0 + timedelta(minutes=5)
        while t <= t1:
            ts = t.astimezone(UTC)
            rows.append({
                "symbol": sym, "ts_utc": ts,
                "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
                "volume": 1000.0, "trade_count": 10, "is_tal": False,
                "available_at": ts,
            })
            t += timedelta(minutes=5)
    return pd.DataFrame(rows)


def test_build_sessions_from_data(cfg):
    d = date(2023, 7, 15)  # Saturday, a trading day in Iran
    bars = _make_bars_5m(["SYM01", "SYM02"], d)
    sessions = C.build_sessions(bars, cfg)
    assert len(sessions) == 1
    row = sessions.iloc[0]
    assert row["session_date"] == d
    assert bool(row["is_trading_day"]) is True
    assert row["source"] == "data"
    # 09:00 and 12:30 Tehran = 05:30 and 09:00 UTC (UTC+3:30, no DST since 2023)
    assert row["open_ts_utc"] == datetime(2023, 7, 15, 5, 30, tzinfo=UTC)
    assert row["close_ts_utc"] == datetime(2023, 7, 15, 9, 0, tzinfo=UTC)
    assert int(row["n_bars_expected"]) == 42


def test_build_sessions_satisfies_contract(cfg):
    bars = _make_bars_5m(["SYM01", "SYM02"], date(2023, 7, 15))
    sessions = C.build_sessions(bars, cfg)
    validate_table(sessions, get_contract("sessions"), "sessions")


def test_build_sessions_two_consecutive_days_not_merged(cfg):
    bars = pd.concat([
        _make_bars_5m(["SYM01"], date(2023, 7, 15)),
        _make_bars_5m(["SYM01"], date(2023, 7, 16)),
    ], ignore_index=True)
    sessions = C.build_sessions(bars, cfg)
    assert len(sessions) == 2
    assert list(sessions["session_date"]) == sorted(sessions["session_date"])


def test_build_sessions_missing_day_falls_back_not_dropped(cfg):
    """A Sat-Wed date inside the range with no bars must not be dropped (8.1)."""
    bars = pd.concat([
        _make_bars_5m(["SYM01"], date(2023, 7, 15)),  # Saturday
        _make_bars_5m(["SYM01"], date(2023, 7, 17)),  # Monday
    ], ignore_index=True)
    sessions = C.build_sessions(bars, cfg)
    assert len(sessions) == 3
    row = sessions.set_index("session_date").loc[date(2023, 7, 16)]
    assert bool(row["is_trading_day"]) is False
    assert row["source"] == "fallback"
    # fallback hours come from config when the data is silent (09:00 Tehran)
    assert row["open_ts_utc"] == datetime(2023, 7, 16, 5, 30, tzinfo=UTC)


def test_build_sessions_empty_input_returns_empty_table(cfg):
    sessions = C.build_sessions(pd.DataFrame(columns=BARS_COLS), cfg)
    assert len(sessions) == 0
    validate_table(sessions, get_contract("sessions"), "sessions")


def test_build_sessions_tal_phase_kept_separate(cfg):
    d = date(2023, 7, 15)
    bars = _make_bars_5m(["SYM01"], d)  # bar ends 09:05 .. 12:30 Tehran
    tal_mask = bars["ts_utc"] >= datetime(2023, 7, 15, 8, 45, tzinfo=UTC)  # 12:15 Tehran
    bars.loc[tal_mask, "is_tal"] = True
    sessions = C.build_sessions(bars, cfg)
    row = sessions.iloc[0]
    assert bool(row["is_trading_day"]) is True
    # TAL starts where its first bar starts (12:15 end -> 12:10 start);
    # continuous trading ends there and the phase runs to the last bar.
    assert row["close_ts_utc"] == datetime(2023, 7, 15, 8, 40, tzinfo=UTC)  # 12:10 Tehran
    assert row["tal_start_ts_utc"] == datetime(2023, 7, 15, 8, 40, tzinfo=UTC)
    assert row["tal_end_ts_utc"] == datetime(2023, 7, 15, 9, 0, tzinfo=UTC)  # 12:30 Tehran


def test_build_sessions_shortened_day(cfg):
    bars = _make_bars_5m(["SYM01"], date(2023, 7, 15), open_h="09:00", close_h="10:00")
    sessions = C.build_sessions(bars, cfg)
    row = sessions.iloc[0]
    assert bool(row["is_trading_day"]) is True
    assert int(row["n_bars_expected"]) == 12


def test_build_sessions_weekend_rows_are_fallback(cfg):
    bars = pd.concat([
        _make_bars_5m(["SYM01"], date(2023, 7, 19)),  # Wednesday
        _make_bars_5m(["SYM01"], date(2023, 7, 22)),  # Saturday
    ], ignore_index=True)
    sessions = C.build_sessions(bars, cfg)
    assert len(sessions) == 4
    idx = sessions.set_index("session_date")
    # Thursday and Friday are inside the range and must appear, closed
    assert bool(idx.loc[date(2023, 7, 20)]["is_trading_day"]) is False
    assert idx.loc[date(2023, 7, 20)]["source"] == "fallback"
    assert bool(idx.loc[date(2023, 7, 21)]["is_trading_day"]) is False
    assert idx.loc[date(2023, 7, 21)]["source"] == "fallback"


# ---------------------------------------------------------------------------
# decision_ts / exec_window (section 8.1)
# ---------------------------------------------------------------------------


def test_decision_ts_is_0830_tehran(cfg):
    assert C.decision_ts(date(2023, 7, 15), cfg) == datetime(2023, 7, 15, 5, 0, tzinfo=UTC)


def test_decision_ts_winter_offset(cfg):
    # Winter 2021 is also UTC+3:30 (DST only ran Mar-Sep until 2022)
    assert C.decision_ts(date(2021, 1, 15), cfg) == datetime(2021, 1, 15, 5, 0, tzinfo=UTC)


def test_exec_window_first_exec_window_minutes(cfg):
    row = pd.Series({
        "session_date": date(2023, 7, 15),
        "open_ts_utc": datetime(2023, 7, 15, 5, 30, tzinfo=UTC),
    })
    start, end = C.exec_window(row, cfg)
    assert start == datetime(2023, 7, 15, 5, 30, tzinfo=UTC)
    assert end == start + timedelta(minutes=cfg.decision.exec_window_minutes)


# ---------------------------------------------------------------------------
# trading_days_ahead -- skip Thursday, Friday and configured closures
# ---------------------------------------------------------------------------


def _sessions_df(dates, trading_days):
    return pd.DataFrame({
        "session_date": list(dates),
        "is_trading_day": [d in trading_days for d in dates],
    })


def test_trading_days_ahead_skips_thursday_friday(cfg):
    dates = [date(2023, 7, 15) + timedelta(days=i) for i in range(10)]
    trading = {d for d in dates if d.weekday() not in (3, 4)}  # closed Thu(3), Fri(4)
    sessions = _sessions_df(dates, trading)
    result = C.trading_days_ahead(sessions, date(2023, 7, 15), 3)
    assert result == [date(2023, 7, 16), date(2023, 7, 17), date(2023, 7, 18)]


def test_trading_days_ahead_respects_closures(cfg):
    dates = [date(2023, 7, 15) + timedelta(days=i) for i in range(10)]
    trading = {d for d in dates if d.weekday() not in (3, 4)}
    trading.discard(date(2023, 7, 17))  # a closure on Monday
    sessions = _sessions_df(dates, trading)
    result = C.trading_days_ahead(sessions, date(2023, 7, 15), 3)
    assert result == [date(2023, 7, 16), date(2023, 7, 18), date(2023, 7, 19)]


def test_trading_days_ahead_excludes_start_date_and_is_bounded(cfg):
    dates = [date(2023, 7, 15), date(2023, 7, 16)]
    sessions = _sessions_df(dates, set(dates))
    assert C.trading_days_ahead(sessions, date(2023, 7, 15), 5) == [date(2023, 7, 16)]


# ---------------------------------------------------------------------------
# closed_market_intervals -- gaps used to accumulate closed-market news
# ---------------------------------------------------------------------------


def _gap_sessions(dates):
    tz = C._tehran_tz()
    sessions = _sessions_df(dates, set(dates))
    sessions["open_ts_utc"] = [
        datetime.combine(d, time(9, 0), tzinfo=tz).astimezone(UTC) for d in dates
    ]
    sessions["close_ts_utc"] = [
        datetime.combine(d, time(12, 30), tzinfo=tz).astimezone(UTC) for d in dates
    ]
    return sessions


def test_closed_market_intervals_between_consecutive_sessions(cfg):
    dates = [date(2023, 7, 15), date(2023, 7, 16)]
    intervals = C.closed_market_intervals(_gap_sessions(dates))
    assert intervals == [(
        datetime(2023, 7, 15, 9, 0, tzinfo=UTC),
        datetime(2023, 7, 16, 5, 30, tzinfo=UTC),
    )]


def test_closed_market_intervals_span_the_weekend(cfg):
    dates = [date(2023, 7, 19), date(2023, 7, 22)]  # Wednesday -> Saturday
    intervals = C.closed_market_intervals(_gap_sessions(dates))
    assert len(intervals) == 1
    start, end = intervals[0]
    assert start == datetime(2023, 7, 19, 9, 0, tzinfo=UTC)
    assert end == datetime(2023, 7, 22, 5, 30, tzinfo=UTC)