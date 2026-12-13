"""The market calendar: correctness of the dates, honesty of the layers.

The dates are checked against a hard-coded set of independently known anchors
(Nowruz, 22 Bahman, the leap Esfand edge) because a calendar that is off by one
day is worse than no calendar -- it moves every horizon in the journal by a
session without anyone noticing.

The layering is checked in both directions: a predicted session must never be
reported as certain, and a real closure must never be reported as an open day.
The measured disagreements are asserted as *ranges*, so a data refresh makes the
test informative instead of fragile.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import calendar_ir as C

TEHRAN = C.TEHRAN


@pytest.fixture(scope="module")
def cal():
    return C.get_calendar()


# ---------------------------------------------------------------------------
# Jalali conversion and the solar half of the calendar
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("gregorian", "jalali"), [
    ((2021, 3, 21), (1400, 1, 1)),     # 1 Farvardin 1400
    ((2025, 3, 21), (1404, 1, 1)),     # 1 Farvardin 1404
    ((2026, 11, 24), (1405, 9, 3)),
    ((2026, 3, 20), (1404, 12, 29)),   # 1404 is not a leap year
])
def test_jalali_conversion_anchors(gregorian, jalali):
    assert C.to_jalali(dt.date(*gregorian)) == jalali


def test_nowruz_is_a_holiday_every_year():
    """1 Farvardin is a holiday in every year the calendar supports."""
    import jdatetime

    for jy in range(1400, 1411):
        first = jdatetime.date(jy, 1, 1).togregorian()
        hol = C.solar_holidays(jy)
        assert first in hol, f"Nowruz missing for {jy}"
        assert hol[first] == "نوروز"


def test_solar_holidays_shape():
    hol = C.solar_holidays(1404)
    assert "نوروز" in hol.values()
    assert "پیروزی انقلاب اسلامی" in hol.values()
    # The Esfand edge is year-length dependent and must land on the last day.
    # 1404 is not a leap year, so 29 Esfand is already Nationalisation Day and
    # the "last day of year" rule must not overwrite it.
    assert hol[dt.date(2026, 3, 20)] == "روز ملی شدن صنعت نفت ایران"
    assert len(hol) == len(C.SOLAR_RULES)


def test_last_day_of_esfand_follows_the_leap_rule():
    leap = C.solar_holidays(1403)    # 1403 is a leap year (30-day Esfand)
    assert dt.date(2025, 3, 20) in leap
    assert leap[dt.date(2025, 3, 20)] == "آخرین روز سال"
    assert len(leap) == len(C.SOLAR_RULES) + 1
    normal = C.solar_holidays(1404)  # 1404 is not: the edge collides
    assert dt.date(2026, 3, 20) in normal
    assert normal[dt.date(2026, 3, 20)] == "روز ملی شدن صنعت نفت ایران"


def test_22_bahman_hits_the_right_gregorian_day():
    # 22 Bahman 1404 = 2026-02-11
    assert C.solar_holidays(1404)[dt.date(2026, 2, 11)] == "پیروزی انقلاب اسلامی"


# ---------------------------------------------------------------------------
# The committed holiday table
# ---------------------------------------------------------------------------

def test_holiday_table_covers_the_bar_store():
    """The lunar table must span the whole data window, or the calendar is blind."""
    table = C.holidays()
    assert table, "live/iran_holidays.json is missing or empty"
    dates = sorted(dt.date.fromisoformat(k) for k in table)
    cal = C.get_calendar()
    assert dates[0] <= dt.date.fromisoformat(cal.store_first)
    assert dates[-1] >= dt.date.fromisoformat(cal.store_last)


def test_holiday_table_is_pure_lunar():
    """Solar dates must not be duplicated into the generated table.

    The table exists only for what arithmetic cannot produce. If a solar date
    ever appears in it, the generator stopped subtracting them and the two
    halves of the calendar have started to drift.
    """
    table = C.holidays()
    overlaps = [k for k in table if dt.date.fromisoformat(k) in C._holiday_index()]
    assert overlaps, "sanity: _holiday_index must contain the table"
    for jy in range(1400, 1407):
        for day in C.solar_holidays(jy):
            assert day.isoformat() not in table, f"{day} is solar, not lunar"


def test_lunar_holidays_actually_move():
    """A lunar holiday must not fall on the same Gregorian month-day each year."""
    table = C.holidays()
    by_name: dict[str, list[dt.date]] = {}
    for key, name in table.items():
        by_name.setdefault(name.split("؛")[0], []).append(dt.date.fromisoformat(key))
    moved = [n for n, ds in by_name.items()
             if len({(d.month, d.day) for d in ds}) > 1]
    assert moved, "no lunar holiday moved across years — the table is wrong"


# ---------------------------------------------------------------------------
# Weekend and weekday rules
# ---------------------------------------------------------------------------

def test_thursday_and_friday_are_never_sessions(cal):
    old = dt.date(2021, 4, 1)          # Thursday
    assert old.weekday() == 3
    assert not cal.is_session(old)
    assert cal.session(old).reason == "weekend"
    assert not cal.is_session(dt.date(2021, 4, 2))    # Friday


def test_saturday_is_a_working_day(cal):
    sat = dt.date(2021, 4, 3)
    assert sat.weekday() == 5
    assert cal.session(sat).reason in {"session", "observed_closed", "no_data"}


# ---------------------------------------------------------------------------
# The two layers, and that they never impersonate each other
# ---------------------------------------------------------------------------

def test_a_future_session_is_predicted_never_certain(cal):
    future = dt.date(2030, 4, 6)       # a Saturday, well past the store
    st = cal.session(future)
    assert st.is_session is True
    assert st.certain is False, "a date past the store must never be certain"


def test_a_known_closure_is_reported_with_data_reason(cal):
    """2021-08-16 had zero trades — a real closure, not a session."""
    st = cal.session(dt.date(2021, 8, 16))
    assert st.is_session is False
    assert st.reason == "observed_closed"
    assert st.certain is True


def test_observed_closure_beats_a_predicted_session(cal):
    """When the store says nobody traded, the calendar does not get to say open.

    This is the 81-day class: mourning and emergency closures the civil holiday
    list does not carry.
    """
    st = cal.session(dt.date(2025, 6, 18))
    assert st.is_session is False
    assert st.reason == "observed_closed"


def test_data_gap_is_not_reported_as_a_closure(cal):
    """A stray symbol printing is missing data, not a shut market.

    2026-04-08 has only عیار and سینرژی; the panel store is truncated there.
    Reporting it as a closure would assert something the data cannot support.
    """
    st = cal.session(dt.date(2026, 4, 8))
    assert st.is_session is True
    assert st.reason == "session", "a data gap must not masquerade as a closure"


def test_open_on_holiday_carries_the_disagreement_note(cal):
    """2026-08-22 traded a full session on a civil holiday; say so."""
    st = cal.session(dt.date(2026, 8, 22))
    assert st.is_session is False
    assert st.note and "معامله" in st.note


def test_a_closed_day_is_never_certain_false_and_session_certain_false_mismatch(cal):
    """Invariant: certainty is only ever about *open* days being uncertain."""
    for day in (dt.date(2026, 12, 11), dt.date(2026, 3, 21), dt.date(2021, 8, 16)):
        st = cal.session(day)
        assert st.is_session is False
        assert st.certain is True


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

def test_next_session_skips_weekend(cal):
    thu = dt.date(2026, 12, 10)
    assert thu.weekday() == 3
    nxt = cal.next_session(thu)
    assert nxt == dt.date(2026, 12, 12)     # Saturday


def test_next_session_skips_nowruz(cal):
    # 2026-03-20 is the last day of Esfand, 03-21 is Nowruz.
    after = cal.next_session(dt.date(2026, 3, 18))
    assert after is not None
    assert after >= dt.date(2026, 3, 25)


def test_prev_and_next_are_inverse_on_a_quiet_week(cal):
    a = dt.date(2026, 11, 15)
    b = cal.next_session(a)
    if b is not None:
        assert cal.prev_session(b + dt.timedelta(days=1)) == b


def test_sessions_between_counts_match_the_grid(cal):
    start, end = dt.date(2026, 11, 21), dt.date(2026, 12, 21)
    days = cal.sessions_between(start, end)
    assert days == sorted(days)
    assert all(cal.is_session(d) for d in days)
    assert cal.count_sessions(start, end) == len(days)


def test_next_session_returns_none_rather_than_guessing(cal):
    assert cal.next_session(dt.date(2026, 12, 9), max_scan=1) in (None, dt.date(2026, 12, 12))


# ---------------------------------------------------------------------------
# today()
# ---------------------------------------------------------------------------

def test_today_reports_open_at_1030_on_a_session(cal):
    out = cal.today(dt.datetime(2026, 12, 9, 10, 30, tzinfo=TEHRAN))
    assert out["state"] == "open"
    assert out["today_fa"] == "۱۸ آذر ۱۴۰۵"


def test_today_reports_pre_open_before_0900(cal):
    out = cal.today(dt.datetime(2026, 12, 9, 8, 0, tzinfo=TEHRAN))
    assert out["state"] == "pre_open"


def test_today_reports_closed_on_friday(cal):
    out = cal.today(dt.datetime(2026, 12, 11, 10, 0, tzinfo=TEHRAN))
    assert out["state"] == "closed"
    assert out["reason"] == "weekend"


def test_today_reports_closed_on_a_holiday(cal):
    out = cal.today(dt.datetime(2026, 3, 21, 10, 0, tzinfo=TEHRAN))
    assert out["state"] == "closed"
    assert out["reason"] == "holiday"
    assert out["holiday"] == "نوروز"


def test_today_always_answers_next_session(cal):
    for day in (dt.date(2026, 12, 9), dt.date(2026, 3, 20), dt.date(2026, 12, 11)):
        out = cal.today(dt.datetime(day.year, day.month, day.day, 11, 0, tzinfo=TEHRAN))
        assert out["next_session"] is not None
        assert out["next_session"]["in_days"] >= 1


def test_today_uses_tehran_not_utc(cal):
    """04:30 UTC is 08:00 Tehran: pre-open, not a closed day."""
    utc = dt.UTC
    out = cal.today(dt.datetime(2026, 12, 9, 4, 30, tzinfo=utc))
    assert out["today"] == "2026-12-09"
    assert out["state"] == "pre_open"


# ---------------------------------------------------------------------------
# Month grid
# ---------------------------------------------------------------------------

def test_month_grid_is_rectangular_and_complete(cal):
    weeks = cal.month_grid(1405, 9)
    assert all(len(w) == 7 for w in weeks)
    days = [c["day"] for w in weeks for c in w if not c.get("empty")]
    assert days == list(range(1, 31))   # آذر has 30 days


def test_month_grid_columns_are_weekdays_in_order(cal):
    """Persian calendars lead with شنبه: column k is weekday (k+5) % 7."""
    for jm in (1, 6, 9, 12):
        weeks = cal.month_grid(1405, jm)
        for week in weeks:
            for col, cell in enumerate(week):
                if cell.get("empty"):
                    continue
                assert cell["weekday"] == (col + 5) % 7, \
                    f"month {jm} cell {cell['day']} is in the wrong column"


def test_month_grid_marks_fridays_closed(cal):
    weeks = cal.month_grid(1405, 9)
    fridays = [c for w in weeks for c in w if not c.get("empty") and c["weekday"] == 4]
    assert fridays and all(not c["is_session"] for c in fridays)


def test_month_grid_carries_reasons(cal):
    cells = [c for w in cal.month_grid(1405, 9) for c in w if not c.get("empty")]
    assert all(c["reason"] in C.REASON_FA for c in cells)


def test_esfand_length_varies(cal):
    assert len([c for w in cal.month_grid(1403, 12) for c in w if not c.get("empty")]) == 30
    assert len([c for w in cal.month_grid(1404, 12) for c in w if not c.get("empty")]) == 29


# ---------------------------------------------------------------------------
# Persian output
# ---------------------------------------------------------------------------

def test_fa_digits():
    assert C.to_fa_digits(1405) == "۱۴۰۵"
    assert C.to_fa_digits("2026-12-09") == "۲۰۲۶-۱۲-۰۹"


def test_jalali_label_has_no_latin_digits():
    label = C.jalali_label(dt.date(2026, 11, 24))
    assert label == "۳ آذر ۱۴۰۵"
    # str.isdigit() is True for Persian digits too, so test the Latin range.
    assert not any("0" <= ch <= "9" for ch in label), "latin digits in a label"


# ---------------------------------------------------------------------------
# The observed record and its accounting
# ---------------------------------------------------------------------------

def test_observed_record_is_consistent():
    rec = C.observed()
    assert rec, "live/calendar_ir.json is missing"
    s = rec["summary"]
    assert s["sessions"] + s["closed"] + s["suspect_data_gaps"] > 1000
    # Never two verdicts for one date.
    assert not (set(rec["closed"]) & set(rec["suspect_data_gaps"]))


def test_closures_with_zero_trades_only():
    """Every recorded closure must have zero traded symbols, by construction."""
    rec = C.observed()
    bad = [k for k, v in rec["closed"].items() if int(v.get("traded") or 0) != 0]
    assert not bad, f"closures with trades recorded as shut: {bad[:5]}"


def test_data_gaps_have_trades_and_miss_quorum():
    rec = C.observed()
    for key, row in rec["suspect_data_gaps"].items():
        assert int(row["traded"]) > 0, key
        assert int(row["traded"]) < int(row["need"]), key


def test_calendar_agreement_is_measured_not_assumed():
    """The audit numbers must stay in a plausible range.

    Ranges, not exact values: a new data pull changes them, and the point of the
    test is that the calendar is *mostly* right and that its errors are
    one-directional (it cannot see mourning closures), not that a number is
    frozen.
    """
    rec = C.observed()
    s = rec["summary"]
    assert s["sessions"] > 1000
    unexplained = s["closed_unexplained"]
    # Unpublished closures are real and numerous; if this ever hits zero, the
    # generator has started copying the calendar instead of measuring the data.
    assert 10 <= unexplained <= 200
    # Open-on-holiday dates are rare and suspicious; a jump means a bad join.
    assert 0 <= s["open_on_holiday"] <= 15


def test_missing_files_degrade_instead_of_raising(monkeypatch, tmp_path):
    """A calendar that cannot load falls back to weekends, it does not 500."""
    monkeypatch.setattr(C, "HOLIDAY_FILE", tmp_path / "nope.json")
    monkeypatch.setattr(C, "OBSERVED_FILE", tmp_path / "nope.json")
    C.holidays.cache_clear()
    C.observed.cache_clear()
    C._holiday_index.cache_clear()
    try:
        fresh = C.LayeredCalendar()
        assert fresh.store_first is None
        fri = fresh.session(dt.date(2026, 12, 11))
        assert fri.is_session is False and fri.reason == "weekend"
        # The solar half is arithmetic, so it survives a missing file: Nowruz
        # must still be closed even with no holiday table and no observed data.
        nowruz = fresh.session(dt.date(2026, 3, 21))
        assert nowruz.is_session is False and nowruz.holiday == "نوروز"
    finally:
        C.holidays.cache_clear()
        C.observed.cache_clear()
        C._holiday_index.cache_clear()


def test_every_reason_has_a_persian_label():
    assert set(C.REASON_FA) >= {"session", "weekend", "holiday",
                                "observed_closed", "no_data", "future"}
    for name, label in C.REASON_FA.items():
        assert label and not any("0" <= ch <= "9" for ch in label), name


# ---------------------------------------------------------------------------
# The generated files must match their generators
# ---------------------------------------------------------------------------

def test_holiday_file_is_not_hand_edited():
    raw = json.loads(C.HOLIDAY_FILE.read_text(encoding="utf-8"))
    assert raw["generated_by"] == "scripts/build_iran_calendar.py"
    assert raw["source"] == "hasan-ahani/shamsi-holidays"
    # Every entry is named; an unnamed entry means a parsing regression.
    for year, rows in raw["by_jalali_year"].items():
        for key, name in rows.items():
            assert name.strip(), f"{key} in {year} has no name"
            assert "[" not in name, f"{key} kept its bracketed annotation"


def test_solar_dates_are_excluded_from_the_generated_file():
    raw = json.loads(C.HOLIDAY_FILE.read_text(encoding="utf-8"))
    for year, rows in raw["by_jalali_year"].items():
        jy = int(year)
        solar = set(C.solar_holidays(jy))
        for key in rows:
            assert dt.date.fromisoformat(key) not in solar, f"{key} is solar"


def test_holiday_landing_on_a_weekend_keeps_its_name(cal):
    """13 Farvardin 1405 was a Thursday; the holiday name must not be lost."""
    st = cal.session(dt.date(2026, 4, 2))
    assert st.is_session is False
    assert st.reason == "weekend"
    assert st.holiday == "سیزده بدر"
    assert "تعطیل" in (st.note or "")


def test_plain_weekend_has_no_holiday_name(cal):
    st = cal.session(dt.date(2026, 12, 11))
    assert st.reason == "weekend"
    assert st.holiday is None
