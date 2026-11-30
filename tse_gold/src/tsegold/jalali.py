"""Jalali (Persian solar) calendar conversion (BLUEPRINT P0.3, §8.1).

Used only at I/O edges (G2). Dates inside the pipeline are Gregorian.

Method: the 33-year arithmetic leap rule, leap iff (25*jy + 11) % 33 < 8,
anchored at 1 Farvardin 1400 = 2021-03-21. This rule is an approximation of
the official astronomical calendar. It is exact for the period used here
(roughly 1300-1500 AH Jalali) but can disagree with official dates in rare
years. Known anchors are tested. Anything outside 1300-1500 must be checked
against an official source before use.

`jdatetime` was the intended package but could not be installed (SSL error
on PyPI), so this module is self-contained.
"""

from __future__ import annotations

import datetime as dt

_ANCHOR_JY = 1400
_ANCHOR_G = dt.date(2021, 3, 21)  # 1 Farvardin 1400
_MIN_JY = 1300
_MAX_JY = 1500


def is_leap(jy: int) -> bool:
    """True when Esfand has 30 days in Jalali year jy (33-year rule)."""
    return (25 * jy + 11) % 33 < 8


def jalali_month_length(jy: int, jm: int) -> int:
    if not 1 <= jm <= 12:
        raise ValueError(f"Jalali month out of range: {jm}")
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_leap(jy) else 29


def _year_len(jy: int) -> int:
    return 366 if is_leap(jy) else 365


def _check_year(jy: int) -> None:
    if not _MIN_JY <= jy <= _MAX_JY:
        raise ValueError(f"Jalali year {jy} outside supported range {_MIN_JY}-{_MAX_JY}")


def _days_between_year_starts(jy: int) -> int:
    """Days from 1 Farvardin of the anchor year to 1 Farvardin of jy (signed)."""
    if jy >= _ANCHOR_JY:
        return sum(_year_len(y) for y in range(_ANCHOR_JY, jy))
    return -sum(_year_len(y) for y in range(jy, _ANCHOR_JY))


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> dt.date:
    _check_year(jy)
    if not 1 <= jm <= 12:
        raise ValueError(f"Jalali month out of range: {jm}")
    ml = jalali_month_length(jy, jm)
    if not 1 <= jd <= ml:
        raise ValueError(f"Jalali day {jd} invalid for {jy}/{jm} (length {ml})")
    offset = _days_between_year_starts(jy)
    offset += sum(jalali_month_length(jy, m) for m in range(1, jm))
    offset += jd - 1
    return _ANCHOR_G + dt.timedelta(days=offset)


def gregorian_to_jalali(g: dt.date) -> tuple[int, int, int]:
    n = (g - _ANCHOR_G).days
    jy = _ANCHOR_JY
    if n >= 0:
        while n >= _year_len(jy):
            n -= _year_len(jy)
            jy += 1
    else:
        while n < 0:
            jy -= 1
            n += _year_len(jy)
    _check_year(jy)
    jm = 1
    while n >= jalali_month_length(jy, jm):
        n -= jalali_month_length(jy, jm)
        jm += 1
    return jy, jm, n + 1
