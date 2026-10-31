"""Tests for session definition and calendar verification.

The point of these tests is that the Thu/Fri rule is *verified per fund*, not
assumed. A fund whose weekday profile is Fri–Tue must be shifted and re-verified,
and excluded if that fails — otherwise a one-day labelling difference between
upstream series silently turns every session into a weekend row.

Note on the detection logic: comparing mean(Sat..Wed) against mean(Thu,Fri) is
not sufficient. A Fri–Tue fund has a quiet Thursday and a busy Friday, so those
two means can still order correctly while the calendar is wrong. The block is
therefore checked weekday by weekday — the first version of `verify_calendar`
had exactly this bug and these tests caught it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.ime_tradability.sessions import (CORE, WEEKEND, apply_calendar,
                                              verify_calendar)

SAT_WED = {5: 0.95, 6: 0.95, 0: 0.95, 1: 0.95, 2: 0.95, 3: 0.02, 4: 0.00}
FRI_TUE = {4: 0.95, 5: 0.95, 6: 0.95, 0: 0.95, 1: 0.95, 2: 0.02, 3: 0.00}
DEAD = {}


def _frame(dow_changes: dict[int, float], start: str = "2026-01-03",
           days: int = 210, fund: str = "f") -> pd.DataFrame:
    """A fund whose close changes on the requested share of each weekday."""
    rng = np.random.default_rng(7)
    idx = pd.date_range(start, periods=days, freq="D")
    px, cur = [], 100.0
    for d in idx:
        if rng.random() < dow_changes.get(d.dayofweek, 0.0):
            cur *= 1.001
        px.append(cur)
    return pd.DataFrame({"fund": fund, "date": idx, "close": px})


def test_verdict_satwed_no_shift():
    d = _frame(SAT_WED)
    v = verify_calendar(d)
    assert v.loc["f", "verdict"] == "Sat-Wed"
    assert v.loc["f", "shift_days"] == 0
    assert v.loc["f", "verified"]


def test_fritue_is_not_accepted_as_satwed():
    """A Fri–Tue fund must not pass unchanged. This is the bug the test caught."""
    d = _frame(FRI_TUE)
    v = verify_calendar(d)
    assert v.loc["f", "verdict"] != "Sat-Wed", "a Fri–Tue fund was accepted unchanged"
    assert v.loc["f", "shift_days"] == 1


def test_flat_fund_is_excluded():
    d = _frame(DEAD)
    v = verify_calendar(d)
    assert v.loc["f", "verdict"] == "excluded"


def test_apply_calendar_drops_thu_fri():
    d = _frame(SAT_WED)
    v = verify_calendar(d)
    out = apply_calendar(d, v)
    assert len(out) > 0
    assert not out["date"].dt.dayofweek.isin(WEEKEND).any(), "Thu/Fri rows survived"
    assert set(out["date"].dt.dayofweek.unique()) <= set(CORE)


def test_apply_calendar_skips_excluded():
    d = _frame(DEAD)
    v = verify_calendar(d)
    out = apply_calendar(d, v)
    assert len(out) == 0, "an excluded fund still produced sessions"


def test_shift_moves_the_block():
    """After the +1 shift a Fri–Tue frame must present a Sat–Wed profile."""
    d = _frame(FRI_TUE)
    v = verify_calendar(d)
    out = apply_calendar(d, v)
    assert len(out) > 0
    g = out.sort_values("date")
    ch = g["close"].diff()
    traded = ch.ne(0) & ch.notna()
    dow = g["date"].dt.dayofweek
    core = traded[dow.isin(CORE)].mean()
    assert core > 0.8, f"after the shift the Sat–Wed change share is only {core:.2f}"


def test_satwed_frame_loses_only_the_weekend():
    d = _frame(SAT_WED)
    v = verify_calendar(d)
    out = apply_calendar(d, v)
    kept = len(out) / len(d)
    assert 0.68 < kept < 0.78, f"kept {kept:.0%} of rows; expected ~5/7 = 71%"
