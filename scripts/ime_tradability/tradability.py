"""Tradability flags, and an attempt to reproduce the 8.4% claim.

The claim under test, from `gitlab_upload/docs/KEY_NUMBERS.md:116`:

    Fund-days where entry + all 5 holding days traded   249 of 2,947 (8.4%)

and the sentence that follows it: "91.6% of the signal sits on days when the fund
did not trade."

Two problems with that sentence, both checkable:

1. `1 - 0.084 = 0.916`, so the 91.6% is just the complement of the row — but the
   row counts *fund-days whose entire 6-day window was clean*, not *days on which
   the fund did not trade*. Those are different quantities, and the second is much
   larger than 8.4% implies.

2. No script in the repository computes 249 or 2,947. Searching `scripts/`,
   `src/` and `reports/` for those tokens returns only that one line.

So this module recomputes the quantity under every plausible definition and
reports which — if any — yields 249.

Because the panel has no `volume` column, "traded" can only mean "the close
changed". That is a proxy for a trade, not proof of one: a fund can trade at an
unchanged price. The proxy is therefore biased *against* tradability, which makes
the 8.4% figure an upper bound on illiquidity rather than a lower bound.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

WINDOW = 20
THRESH = 0.80


def changed(close: pd.Series) -> pd.Series:
    """True where the close differs from the previous session's close.

    The `notna` guard is load-bearing: `Series.diff().ne(0)` returns **True** for
    the first element, because `NaN != 0` evaluates True in pandas. Without the
    guard the very first session of every fund is silently counted as a traded
    day, which biases every tradability share upward.
    """
    d = close.diff()
    return (d.ne(0) & d.notna()).fillna(False)


def change_rate(close: pd.Series, window: int = WINDOW) -> pd.Series:
    """Share of the PREVIOUS `window` sessions with a changed close.

    Shifted by one so the value at t uses t-window..t-1 only. This is the
    ex-ante quantity the amendment's PRIMARY rule requires: at the moment of the
    signal, every input is already known.
    """
    return changed(close).rolling(window, min_periods=window).mean().shift(1)


def primary_flag(close: pd.Series, window: int = WINDOW,
                 thresh: float = THRESH) -> pd.Series:
    """PRIMARY (ex-ante) tradability: >= thresh of the previous window changed."""
    return change_rate(close, window) >= thresh


def fill_day_flag(close: pd.Series) -> pd.Series:
    """SENSITIVITY (ex-post) condition: this session's close differs from prior."""
    return changed(close)


def window_clean(flag: pd.Series, horizon: int = 5, include_entry_day: bool = True) -> pd.Series:
    """True when every session in the holding window passes `flag`.

    `include_entry_day=True` covers d..d+horizon (entry plus the hold);
    `False` covers d+1..d+horizon.
    """
    f = flag.astype(float)
    lo = 0 if include_entry_day else 1
    out = pd.Series(1.0, index=f.index)
    for k in range(lo, horizon + 1):
        out = out * f.shift(-k)
    return out.fillna(0.0).astype(bool)


# ---------------------------------------------------------------------------
# Reproduction of the 8.4% claim
# ---------------------------------------------------------------------------

def reproduce_claim(raw: pd.DataFrame, horizon: int = 5) -> pd.DataFrame:
    """Recompute the tradable-window share under every plausible definition.

    `raw` must be the pre-session-filter long frame (all calendar rows), because
    the 8.4% claim was made on the 150-row-per-fund panel that includes Thu/Fri.
    """
    rows = []

    # universe variants: with/without lotus, with/without the anomalous rosegold
    for label, excl in [
        ("29 funds (lotus out)", {"ime_fund_lotus"}),
        ("30 funds (all but ayar)", set()),
        ("28 funds (lotus + rosegold out)", {"ime_fund_lotus", "ime_fund_rosegold",
                                             "ime_fund_rosegold_rosgold"}),
    ]:
        d = raw[~raw["fund_raw"].isin(excl)] if "fund_raw" in raw else raw[~raw["fund"].isin(excl)]
        wide = d.pivot_table(index="date", columns="fund", values="close", aggfunc="last").sort_index()
        if wide.empty:
            continue
        ch = wide.diff().ne(0)

        for defn, inc in [("d..d+5", True), ("d+1..d+5", False)]:
            clean = pd.DataFrame(
                {c: window_clean(ch[c], horizon, include_entry_day=inc) for c in ch.columns})
            n_cells = int(clean.size)
            n_clean = int(clean.to_numpy().sum())
            rows.append({
                "universe": label, "funds": wide.shape[1], "rows": len(wide),
                "window": defn, "cells": n_cells, "clean": n_clean,
                "share": n_clean / n_cells if n_cells else np.nan,
            })

        # a third definition: only cells where a premium could exist at all
        rows.append({
            "universe": label, "funds": wide.shape[1], "rows": len(wide),
            "window": "d..d+5 (changed cells only)",
            "cells": int(ch.iloc[1:].to_numpy().sum()),
            "clean": int(window_clean(ch.stack().unstack(), horizon).to_numpy().sum()),
            "share": np.nan,
        })

    out = pd.DataFrame(rows)
    out["share_pct"] = (out["share"] * 100).round(2)
    return out


def tradable_share_by_session(panel: pd.DataFrame, horizon: int = 5) -> pd.DataFrame:
    """After the Sat–Wed filter: how many signal-days are tradable at t+1 and t+1+h."""
    rows = []
    for f, g in panel.groupby("fund", sort=True):
        g = g.sort_values("date")
        ch = changed(g["close"])
        clean_entry = ch.shift(-1).fillna(False).astype(bool)     # t+1 traded
        clean_hold = window_clean(ch, horizon, include_entry_day=False)  # t+1..t+h
        rows.append({
            "fund": f, "sessions": len(g),
            "tradable_t1": int(clean_entry.sum()),
            "tradable_window": int(clean_hold.sum()),
            "share_t1": float(clean_entry.mean()),
            "share_window": float(clean_hold.mean()),
        })
    return pd.DataFrame(rows).set_index("fund")


def summary(panel: pd.DataFrame, horizon: int = 5) -> dict:
    """Headline numbers for the report."""
    prim = panel.groupby("fund", group_keys=False).apply(
        lambda g: primary_flag(g.sort_values("date")["close"]), include_groups=False)
    prim.index = panel.index
    return {
        "fund_sessions": int(len(panel)),
        "primary_pass": int(prim.fillna(False).sum()),
        "primary_share": float(prim.fillna(False).mean()),
        "fill_day_pass": int(changed(panel.sort_values(["fund", "date"])["close"]).sum()),
    }
