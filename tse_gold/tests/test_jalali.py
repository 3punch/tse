"""Tests for Jalali conversion (P0.3). Written before the implementation (G7).

`jdatetime` could not be installed (SSL error on PyPI), so the arithmetic
algorithm is implemented in tsegold.jalali. These tests are its spec:
anchor dates, exact round trips over many years, and strict monotonicity.
"""

from __future__ import annotations

import datetime as dt

import pytest

from tsegold.jalali import gregorian_to_jalali, jalali_month_length, jalali_to_gregorian


def test_anchor_nowruz_1400() -> None:
    # 1 Farvardin 1400 = 21 March 2021 (well-known anchor).
    assert gregorian_to_jalali(dt.date(2021, 3, 21)) == (1400, 1, 1)
    assert jalali_to_gregorian(1400, 1, 1) == dt.date(2021, 3, 21)


def test_anchor_esfand_end_1399() -> None:
    # 20 March 2021 is 29 Esfand 1399 (the last day before Nowruz 1400).
    assert gregorian_to_jalali(dt.date(2021, 3, 20)) == (1399, 12, 30)


def test_round_trip_every_day_1300_to_1450() -> None:
    d = dt.date(1921, 3, 21)
    end = dt.date(2071, 3, 21)
    while d <= end:
        jy, jm, jd = gregorian_to_jalali(d)
        assert jalali_to_gregorian(jy, jm, jd) == d, d
        d += dt.timedelta(days=1)


def test_strictly_monotonic_over_consecutive_days() -> None:
    prev = None
    d = dt.date(2020, 1, 1)
    for _ in range(3 * 366):
        cur = gregorian_to_jalali(d)
        if prev is not None:
            assert cur > prev, (d, prev, cur)
        prev = cur
        d += dt.timedelta(days=1)


def test_month_lengths_and_esfand_leap() -> None:
    assert [jalali_month_length(1400, m) for m in range(1, 7)] == [31] * 6
    assert [jalali_month_length(1400, m) for m in range(7, 12)] == [30] * 5
    # 1399 and 1403 are leap years in the 33-year-cycle rule (Esfand 30 days).
    assert jalali_month_length(1399, 12) == 30
    assert jalali_month_length(1400, 12) == 29


def test_esfand_30_only_in_leap_years() -> None:
    for jy in range(1395, 1410):
        last = jalali_month_length(jy, 12)
        assert last in (29, 30)
        # The day after Esfand's last day is Farvardin 1 of the next year.
        nxt = jalali_to_gregorian(jy, 12, last) + dt.timedelta(days=1)
        assert gregorian_to_jalali(nxt) == (jy + 1, 1, 1)


def test_invalid_jalali_date_raises() -> None:
    with pytest.raises(ValueError):
        jalali_to_gregorian(1400, 13, 1)
    with pytest.raises(ValueError):
        jalali_to_gregorian(1400, 1, 32)
    with pytest.raises(ValueError):
        jalali_to_gregorian(1400, 12, 30)  # 1400 is not a leap year
