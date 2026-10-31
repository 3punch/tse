"""Tests for the tradability flags and the 8.4% reproduction."""

from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.ime_tradability.tradability import (change_rate, changed,
                                                 fill_day_flag, primary_flag,
                                                 reproduce_claim, window_clean)


def _close(pattern: list[bool]) -> pd.Series:
    """Build a close series whose changes follow `pattern` exactly."""
    idx = pd.date_range("2026-01-03", periods=len(pattern), freq="D")
    px, cur = [], 100.0
    for i, ch in enumerate(pattern):
        if i and ch:
            cur *= 1.001
        px.append(cur)
    return pd.Series(px, index=idx)


def test_changed_matches_pattern():
    pat = [True, True, False, True, False, True, True, True]
    ch = changed(_close(pat))
    assert list(ch.astype(int)) == [0] + [int(x) for x in pat[1:]]


def test_change_rate_is_ex_ante():
    """change_rate at t must not depend on the close at t."""
    pat = [True] * 40
    c1 = _close(pat)
    r1 = change_rate(c1, 20)

    c2 = c1.copy()
    c2.iloc[30] *= 1.5            # change only the price at t=30
    r2 = change_rate(c2, 20)

    assert np.allclose(r1.iloc[:31].to_numpy(), r2.iloc[:31].to_numpy(), equal_nan=True), \
        "change_rate at t depends on t; it is not ex-ante"
    assert r1.iloc[30] == r1.iloc[30]  # not NaN


def test_primary_flag_threshold():
    # 16 of 20 changed = 0.80 -> passes; 15 of 20 = 0.75 -> fails
    pat_ok = [True] * 20 + [True] * 20
    pat_bad = [True] * 15 + [False] * 5 + [True] * 20
    ok = primary_flag(_close(pat_ok), 20, 0.80)
    bad = primary_flag(_close(pat_bad), 20, 0.80)
    assert bool(ok.iloc[-1]) is True
    assert bool(bad.iloc[20]) is False


def test_window_clean_requires_every_day():
    pat = [True] * 30
    pat[25] = False                       # one stale day inside the window
    w = window_clean(changed(_close(pat)), horizon=5, include_entry_day=True)
    # the window at t=20 covers 20..25, which contains the stale day
    assert bool(w.iloc[20]) is False, "a stale day inside the window was not caught"
    # the window at t=10 covers 10..15, which does not
    assert bool(w.iloc[10]) is True


def test_fill_day_flag():
    pat = [True, False, True, True]
    f = fill_day_flag(_close(pat))
    assert list(f.astype(int)) == [0, 0, 1, 1]


def test_reproduce_claim_returns_all_definitions():
    """Smoke test on a small synthetic panel: shapes and shares must be sane."""
    rng = np.random.default_rng(3)
    idx = pd.date_range("2026-01-01", periods=60, freq="D")
    rows = []
    for f in ("a", "b"):
        px, cur = [], 100.0
        for _ in idx:
            if rng.random() < 0.7:
                cur *= 1.001
            px.append(cur)
        rows.append(pd.DataFrame({"fund": f, "fund_raw": f, "date": idx, "close": px}))
    raw = pd.concat(rows, ignore_index=True)

    out = reproduce_claim(raw, horizon=5)
    assert len(out) >= 4
    assert {"universe", "window", "cells", "clean", "share"} <= set(out.columns)
    assert out["clean"].le(out["cells"]).all(), "clean windows exceed total cells"
    assert out["share"].dropna().between(0, 1).all()
