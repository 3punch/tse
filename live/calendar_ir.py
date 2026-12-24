"""The Tehran market calendar: what *should* be open, and what *was*.

Why this module exists
----------------------
Three places used to answer "is the market open today?" in three different
ways:

    live/api.py       `now.weekday() in (3, 4)`          -- weekend only
    live/scorer.py    walk back past Thu/Fri             -- weekend only
    live/bars.py      derive sessions from the bars      -- data only

The first two do not know about holidays, so on 22 Bahman or during Nowruz the
UI said "open", and coverage checks expected a session that never happened.
The third is ground truth but only exists after the fact, and cannot answer a
question about tomorrow. Neither is wrong; they answer different questions.

So this module separates the two questions explicitly, and never lets one
impersonate the other:

    expected session  -- what the calendar predicts.  Sat-Wed, minus holidays.
                         Available for *any* date, including the future.
    observed session  -- what the bar store recorded.  Ground truth, but only
                         for the past, and only as good as the store.

A date is a session when it is a trading weekday and neither layer closes it:

    expected(d) and not observed_closed(d)

`LayeredCalendar.session(d)` states which layer decided, so a caller can tell
"nobody traded, the market was shut" from "the calendar says holiday" from
"this is a Friday".

Measured accuracy (34 symbols, 2021-03-27 → 2026-11-24, 1,479 trading-weekdays)
-------------------------------------------------------------------------------
The calendar predicts 1,376 open days; the bar store shows 1,298 at a 50%
quorum. Disagreements are **one-directional by design**:

    predicted open, observed closed      81 days
        mourning closures (Muharram/صفر), riot and weather closures, and the
        Iranian New Year extension -- none of which are published in advance.

    predicted closed, observed open       3 days
        2026-08-22, 2026-08-31, 2026-11-14 -- late-2026 data anomalies where a
        full session exists on a day the civil calendar marks as a holiday.

That distribution is the honest limitation: the calendar can tell you a day is
*possible*, but only data can tell you the market actually opened. So a
predicted session is never reported as certain, and the 81 disagreements are
recorded in `live/calendar_ir.json` where the UI can show them rather than
being smoothed away.

Quorum
------
"Some symbol traded" is the wrong test for a session. Two symbols (`عیار`,
`سینرژی`) traded on nearly every day in the 2026 window of the store, so an
any-trade rule reports a session on Nowruz. A date is an observed session only
when at least `QUORUM` of the listed symbols traded. At 0.5 the store yields
1,298 sessions; at 0.68 it yields 1,341 -- the difference is the 2-symbol days.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import jdatetime

ROOT = Path(__file__).resolve().parent.parent
HOLIDAY_FILE = Path(__file__).resolve().parent / "iran_holidays.json"
OBSERVED_FILE = Path(__file__).resolve().parent / "calendar_ir.json"

TEHRAN = ZoneInfo("Asia/Tehran")

# Python weekday(): Mon=0 .. Sun=6. The Iranian trading week is Sat-Wed.
SAT, SUN, MON, TUE, WED, THU, FRI = 5, 6, 0, 1, 2, 3, 4
TRADING_WEEKDAYS = frozenset({SAT, SUN, MON, TUE, WED})
WEEKEND = frozenset({THU, FRI})
WEEKDAY_FA = {SAT: "شنبه", SUN: "یکشنبه", MON: "دوشنبه", TUE: "سه شنبه",
              WED: "چهارشنبه", THU: "پنجشنبه", FRI: "جمعه"}

# A date is an observed session when this share of the symbols listed that day
# actually traded. See the module docstring for why "any trade" fails.
QUORUM = 0.5

# Fixed solar holidays, (Jalali month, day). Arithmetic, never drifts, so it is
# derived here rather than stored. The last day of Esfand is year-length
# dependent and added in `solar_holidays`.
SOLAR_RULES: dict[tuple[int, int], str] = {
    (1, 1): "نوروز",
    (1, 2): "عیدنوروز",
    (1, 3): "عیدنوروز",
    (1, 4): "عیدنوروز",
    (1, 12): "روز جمهوری اسلامی",
    (1, 13): "سیزده بدر",
    (3, 14): "رحلت امام خمینی",
    (3, 15): "قیام ۱۵ خرداد",
    (11, 22): "پیروزی انقلاب اسلامی",
    (12, 29): "روز ملی شدن صنعت نفت ایران",
}

# Continuous-auction hours for equities, as (first date they apply, open, close),
# oldest first. A schedule rather than two constants because the exchange moves
# the bell: a single constant is either wrong today or wrong for every past date.
# When it moves again, append a row; never edit an old one.
#
# 2026-12-29 (8 Dey 1405): the exchange announced 09:00-13:00, followed by
# trading-at-last 13:00-13:15. TAL is not in the window: it prints at the closing
# price, so "open" here means "the price can still move".
SESSION_SCHEDULE: tuple[tuple[dt.date, dt.time, dt.time], ...] = (
    (dt.date.min, dt.time(9, 0), dt.time(12, 30)),
    (dt.date(2026, 12, 29), dt.time(9, 0), dt.time(13, 0)),
)


def session_hours(day: dt.date) -> tuple[dt.time, dt.time]:
    """(open, close) of the continuous session under the rules in force on `day`."""
    for since, opens, closes in reversed(SESSION_SCHEDULE):
        if day >= since:
            return opens, closes
    raise ValueError(f"no session hours for {day}")          # unreachable: date.min


def session_window(day: dt.date) -> str:
    """The session hours of `day` as the UI prints them."""
    opens, closes = session_hours(day)
    return f"{opens:%H:%M}–{closes:%H:%M}"


def after_close(now: dt.datetime) -> bool:
    """Has the bell already rung for `now`'s own date? Expects Tehran time."""
    return (now.hour, now.minute) > (session_hours(now.date())[1].hour,
                                     session_hours(now.date())[1].minute)

REASON_FA = {
    "session": "جلسهٔ معاملاتی",
    "weekend": "پنجشنبه/جمعه — تعطیل هفتگی",
    "holiday": "تعطیل رسمی",
    "observed_closed": "بازار بسته بود (بدون معامله)",
    "no_data": "داده ای برای این روز نیست",
    "future": "آینده — فقط پیش بینی تقویم",
}


# ---------------------------------------------------------------------------
# Data files
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def holidays() -> dict[str, str]:
    """ISO date -> Persian name, for every known holiday. Cached.

    Returns {} and never raises when the file is missing: a calendar that
    cannot load must degrade to "weekends only", not take the API down.
    """
    try:
        raw = json.loads(HOLIDAY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for year in (raw.get("by_jalali_year") or {}).values():
        out.update(year)
    return out


@lru_cache(maxsize=1)
def observed() -> dict:
    """The observed-session record written by scripts/build_observed_sessions.py."""
    try:
        return json.loads(OBSERVED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _observed_sets():
    """(closed, closed_why, data_gaps, open_on_holiday) keyed by ISO date.

    `closed` is a real closure (nobody traded). `data_gaps` are weekdays where a
    stray symbol printed but the store clearly has no session -- those must not
    be reported as "the market was closed". See scripts/build_observed_sessions.py.
    """
    rec = observed()
    closed = {k: int(v.get("traded") or 0) for k, v in (rec.get("closed") or {}).items()}
    reasons = {k: str(v.get("why") or "") for k, v in (rec.get("closed") or {}).items()}
    gaps = set((rec.get("suspect_data_gaps") or {}).keys())
    anomalies = {k: str(v) for k, v in (rec.get("open_on_holiday") or {}).items()}
    return closed, reasons, gaps, anomalies


# ---------------------------------------------------------------------------
# Jalali helpers -- I/O edges only, exactly as tsegold.jalali documents
# ---------------------------------------------------------------------------

def to_jalali(day: dt.date) -> tuple[int, int, int]:
    j = jdatetime.date.fromgregorian(date=day)
    return j.year, j.month, j.day


def jalali_label(day: dt.date) -> str:
    """e.g. '۳ آذر ۱۴۰۵'. Persian digits, Gregorian-input, Jalali-output."""
    jy, jm, jd = to_jalali(day)
    months = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
              "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
    return f"{to_fa_digits(jd)} {months[jm - 1]} {to_fa_digits(jy)}"


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def to_fa_digits(value) -> str:
    return str(value).translate(_FA_DIGITS)


def solar_holidays(jy: int) -> dict[dt.date, str]:
    """Fixed-date holidays for one Jalali year, including the Esfand edge.

    In a leap year Esfand has 30 days and the 30th is the extra holiday. In a
    normal year Esfand has 29 and that date is *already* 29 Esfand -- روز ملی
    شدن صنعت نفت -- so the two rules collide on the same day. `setdefault`
    keeps the meaningful name instead of replacing it with "last day of year".
    """
    out = {jdatetime.date(jy, m, d).togregorian(): name
           for (m, d), name in SOLAR_RULES.items()}
    last = 30 if jdatetime.date(jy, 12, 1).isleap() else 29
    out.setdefault(jdatetime.date(jy, 12, last).togregorian(), "آخرین روز سال")
    return out


def month_length(jy: int, jm: int) -> int:
    """Days in a Jalali month, including the 29/30 Esfand edge."""
    if not 1 <= jm <= 12:
        raise ValueError(f"Jalali month out of range: {jm}")
    if jm == 12:
        return 30 if jdatetime.date(jy, 12, 1).isleap() else 29
    return 31 if jm <= 6 else 30


@lru_cache(maxsize=1)
def _holiday_index() -> dict[dt.date, str]:
    """Solar (derived) + lunar (table), indexed by Gregorian date, cached.

    Covers a decade either side of the bar store so a caller never has to pass
    a range. Solar wins a collision: it is the half that cannot be wrong.
    """
    out: dict[dt.date, str] = {}
    for key, name in holidays().items():
        out.setdefault(dt.date.fromisoformat(key), name)
    for jy in range(1390, 1421):
        for day, name in solar_holidays(jy).items():
            out.setdefault(day, name)
    return out


def all_holidays() -> dict[dt.date, str]:
    """Every known holiday date -> Persian name."""
    return _holiday_index()


# ---------------------------------------------------------------------------
# The layered calendar
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DayStatus:
    """One day's verdict, with the layer that decided it.

    `is_session` is the answer to "could you trade?".
    `certain` is False whenever the answer rests on prediction rather than on
    the store: a future date, or a weekday past the end of the bar store. The
    UI must not render an uncertain session as a confirmed one.
    """

    date: dt.date
    is_session: bool
    reason: str
    certain: bool
    holiday: str | None = None
    observed_traded: int | None = None
    note: str | None = None

    @property
    def weekday(self) -> int:
        return self.date.weekday()

    @property
    def weekday_fa(self) -> str:
        return WEEKDAY_FA[self.weekday]

    def as_dict(self) -> dict:
        return {
            "date": self.date.isoformat(),
            "date_fa": jalali_label(self.date),
            "jalali": "-".join(str(x) for x in to_jalali(self.date)),
            "weekday": self.weekday,
            "weekday_fa": self.weekday_fa,
            "is_session": self.is_session,
            "reason": self.reason,
            "reason_fa": REASON_FA.get(self.reason, self.reason),
            "certain": self.certain,
            "holiday": self.holiday,
            "observed_traded": self.observed_traded,
            "note": self.note,
        }


class LayeredCalendar:
    """Prediction + observation, kept apart and reconciled on demand."""

    def __init__(self) -> None:
        self._closed, self._closed_why, self._gaps, self._anomalies = _observed_sets()
        rec = observed()
        self.store_first = rec.get("first")
        self.store_last = rec.get("last")
        self.quorum = float(rec.get("quorum") or QUORUM)

    # -- prediction ------------------------------------------------------
    def expected(self, day: dt.date) -> DayStatus:
        """The calendar's own answer, ignoring the bar store entirely."""
        if day.weekday() in WEEKEND:
            # A holiday that falls on a Thursday/Friday is still closed either
            # way, but the name matters: 13 Farvardin 1405 landed on a Thursday
            # and calling it just "پنجشنبه" hides that it was also سیزده بدر.
            hol = _holiday_index().get(day)
            note = WEEKDAY_FA[day.weekday()]
            if hol:
                note = f"{note} و تعطیل رسمی"
            return DayStatus(day, False, "weekend", True, holiday=hol, note=note)
        name = _holiday_index().get(day)
        if name:
            return DayStatus(day, False, "holiday", True, holiday=name)
        return DayStatus(day, True, "session", False)

    # -- observation -----------------------------------------------------
    def _observed_status(self, day: dt.date) -> DayStatus | None:
        """None when the day is outside the store's coverage."""
        key = day.isoformat()
        if not self.store_first or not self.store_last:
            return None
        if not (self.store_first <= key <= self.store_last):
            return None
        if key not in self._closed:
            return None
        traded = self._closed[key]
        why = self._closed_why.get(key) or "بدون معامله"
        if why == "no_bars":
            # Nobody traded at all. That is a real closure.
            return DayStatus(day, False, "observed_closed", True,
                             observed_traded=traded, note=why)
        # Some symbols traded, but not enough to call it a session. This is a
        # partial day — most often the store simply stops mid-collection, as on
        # its last date (1 of 14 symbols). Reporting that as "the market was
        # closed" would overstate what the data knows, so it is "no data".
        return DayStatus(day, False, "no_data", False,
                         observed_traded=traded,
                         note=f"تنها {to_fa_digits(traded)} نماد از حد نصاب "
                              "معامله کردند — روز ناقص")

    # -- reconciliation --------------------------------------------------
    def session(self, day: dt.date) -> DayStatus:
        """The real answer: expected session AND not observed closed."""
        predicted = self.expected(day)
        observed_closed = self._observed_status(day)

        if observed_closed is not None:
            if predicted.is_session:
                # The calendar said open, the store says nobody traded. The
                # store wins, and the disagreement is worth surfacing: these
                # are mourning and emergency closures the civil list omits.
                return observed_closed
            return predicted  # both agree it was closed; keep the calendar's name

        if not predicted.is_session:
            # Both layers agree the day was closed. If the store saw trades
            # anyway, the calendar was wrong and the note says so -- that is
            # the case the UI must not hide.
            note = self._anomalies.get(day.isoformat()) or predicted.note
            return DayStatus(day, False, predicted.reason, predicted.certain,
                             holiday=predicted.holiday, note=note)

        # A predicted session. Certain only when a future date is impossible
        # AND the store covers the day (so its silence means "it traded").
        key = day.isoformat()
        covered = bool(self.store_first and self.store_last
                       and self.store_first <= key <= self.store_last)
        note = self._anomalies.get(key)
        return DayStatus(day, True, "session", covered,
                         note=note)

    def is_session(self, day: dt.date) -> bool:
        return self.session(day).is_session

    # -- navigation ------------------------------------------------------
    def next_session(self, after: dt.date, *, max_scan: int = 60) -> dt.date | None:
        """First session strictly after `after`, predicted for future dates.

        Returns None rather than guessing when the scan runs out: a calendar
        that cannot see the answer must say so.
        """
        day = after + dt.timedelta(days=1)
        for _ in range(max_scan):
            if self.is_session(day):
                return day
            day += dt.timedelta(days=1)
        return None

    def prev_session(self, before: dt.date, *, max_scan: int = 60) -> dt.date | None:
        day = before - dt.timedelta(days=1)
        for _ in range(max_scan):
            if self.is_session(day):
                return day
            day -= dt.timedelta(days=1)
        return None

    def sessions_between(self, start: dt.date, end: dt.date) -> list[dt.date]:
        """Sessions in [start, end], inclusive, in order."""
        out, day = [], start
        while day <= end:
            if self.is_session(day):
                out.append(day)
            day += dt.timedelta(days=1)
        return out

    def count_sessions(self, start: dt.date, end: dt.date) -> int:
        return len(self.sessions_between(start, end))

    # -- today -----------------------------------------------------------
    def today(self, at: dt.datetime | None = None) -> dict:
        """Everything the UI needs for "right now", in one object."""
        now = (at or dt.datetime.now(TEHRAN)).astimezone(TEHRAN)
        today = now.date()
        status = self.session(today)
        nxt = self.next_session(today)
        next_session = None if nxt is None else {
            "date": nxt.isoformat(), "date_fa": jalali_label(nxt),
            "weekday_fa": WEEKDAY_FA[nxt.weekday()],
            "in_days": (nxt - today).days,
            "session_window": session_window(nxt),
        }
        hm = now.hour * 60 + now.minute
        opens, closes = session_hours(today)
        open_m = opens.hour * 60 + opens.minute
        close_m = closes.hour * 60 + closes.minute

        if not status.is_session:
            state = "closed"
        elif open_m <= hm <= close_m:
            state = "open"
        else:
            state = "closed" if hm > close_m else "pre_open"

        return {
            "now_local": now.isoformat(),
            "today": today.isoformat(),
            "today_fa": jalali_label(today),
            "weekday_fa": WEEKDAY_FA[today.weekday()],
            "state": state,
            "is_session": status.is_session,
            "certain": status.certain,
            "reason": status.reason,
            "reason_fa": REASON_FA.get(status.reason, status.reason),
            "holiday": status.holiday,
            "note": status.note,
            "next_session": next_session,
            "session_window": session_window(today),
            "coverage": {"first": self.store_first, "last": self.store_last,
                         "quorum": self.quorum},
        }

    # -- calendar grid ---------------------------------------------------
    def month_grid(self, jy: int, jm: int) -> list[dict]:
        """One Jalali month as weeks of day cells, for the UI grid.

        Returned Sunday-first like the Persian calendar apps (شنبه first), with
        leading/trailing cells for the neighbouring month so the grid is
        rectangular. Every cell carries the reason it is or is not a session.
        """
        length = month_length(jy, jm)
        cells: list[dict] = []
        first = jdatetime.date(jy, jm, 1).togregorian()
        # Jalali weeks start on Saturday; python's weekday() has Sat=5.
        lead = (first.weekday() - SAT) % 7
        for _ in range(lead):
            cells.append({"empty": True})
        for jd in range(1, length + 1):
            g = jdatetime.date(jy, jm, jd).togregorian()
            st = self.session(g)
            cells.append({"empty": False, "day": jd, **st.as_dict()})
        while len(cells) % 7:
            cells.append({"empty": True})
        return [cells[i:i + 7] for i in range(0, len(cells), 7)]


@lru_cache(maxsize=8)
def get_calendar() -> LayeredCalendar:
    return LayeredCalendar()
