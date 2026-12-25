"""The exchange moved the bell on 2026-12-29 (8 Dey 1405): 12:30 -> 13:00."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from live import api
from live import bars as B
from live import calendar_ir as C

BEFORE, FIRST = date(2026, 12, 28), date(2026, 12, 29)


def _at(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=C.TEHRAN)


def test_the_change_date_is_8_dey_1405():
    assert C.to_jalali(FIRST) == (1405, 10, 8)
    assert C.session_window(BEFORE) == "09:00–12:30"
    assert C.session_window(FIRST) == "09:00–13:00"
    assert C.session_window(date(2022, 1, 1)) == "09:00–12:30"


@pytest.mark.parametrize("day,hour,minute,state", [
    (BEFORE, 8, 59, "pre_open"), (BEFORE, 12, 30, "open"), (BEFORE, 12, 45, "closed"),
    (FIRST, 8, 59, "pre_open"), (FIRST, 12, 45, "open"), (FIRST, 13, 0, "open"),
    (FIRST, 13, 1, "closed"),
])
def test_market_state_follows_the_hours_of_that_day(day, hour, minute, state):
    now = _at(day, hour, minute)
    assert C.get_calendar().today(now)["state"] == state
    assert api._market_status(now) == ("open" if state == "open" else "closed")


def test_the_eve_of_the_change_announces_tomorrows_hours():
    d = C.get_calendar().today(_at(BEFORE, 20, 0))
    assert d["session_window"] == "09:00–12:30"
    assert d["next_session"]["date"] == FIRST.isoformat()
    assert d["next_session"]["session_window"] == "09:00–13:00"


@pytest.mark.parametrize("day,starts_today", [(BEFORE, False), (FIRST, True)])
def test_planning_at_1245_can_start_today_only_under_the_new_hours(day, starts_today):
    with patch("live.api_features.datetime") as fake:
        fake.now.return_value = _at(day, 12, 45)
        d = TestClient(api.app).get("/api/calendar/plan", params={"horizon": 3}).json()
    assert d["starts_today"] is starts_today


def _bars(days_and_close: list[tuple[str, str]], stray: str | None = None) -> pd.DataFrame:
    """5-minute bars from 09:00 to each day's close; the price is the bar number."""
    rows = []
    for day, close in days_and_close:
        for i, ts in enumerate(pd.date_range(f"{day} 09:00", f"{day} {close}", freq="5min")):
            rows.append((ts, 100.0 + i))
    if stray:
        rows.append((pd.Timestamp(stray), 1.0))
    df = pd.DataFrame(rows, columns=["DateTime", "Close"])
    for c in ("Open", "High", "Low"):
        df[c] = df["Close"]
    df["Volume"], df["TradeCount"] = 10, 1
    return df.sort_values("DateTime").reset_index(drop=True)


def test_the_last_half_hour_is_kept_in_the_month_of_the_change():
    """Two long days cannot move a monthly percentile: the close was cut at 12:30."""
    old = [(d.strftime("%Y-%m-%d"), "12:25")
           for d in pd.bdate_range("2026-12-01", "2026-12-28")]
    df = _bars(old + [("2026-12-29", "12:55"), ("2026-12-30", "12:55")],
               stray="2026-12-10 12:50")
    daily = B.resample(df, "1d")
    assert daily.loc["2026-12-29", "Close"] == 147.0            # the 12:55 bar
    assert daily.loc["2026-12-30", "Close"] == 147.0
    assert daily.loc["2026-12-10", "Close"] == 141.0, "a stray bar before the change stays out"


def test_other_months_keep_their_derived_window():
    df = _bars([(d.strftime("%Y-%m-%d"), "12:25")
                for d in pd.bdate_range("2026-11-01", "2026-11-30")],
               stray="2026-11-10 12:50")
    assert B.resample(df, "1d").loc["2026-11-10", "Close"] == 141.0
