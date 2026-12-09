"""Session definition and calendar verification.

Thursday and Friday rows in the IME fund panel are calendar forward-fill
artefacts: 95.2% and 99.8% of them carry a close identical to the previous row,
against 4.5-8.9% on Saturday through Wednesday. Treating them as sessions
inflates the stale share to ~29% and — the thing that actually matters — makes
any "tradable day" count meaningless.

Rule 1 of the amendment: a session is a row on Saturday through Wednesday.

Rule 5 requires that this be *verified per fund*, not assumed: a fund whose
weekday profile is Fri–Tue is shifted one day and re-verified, and excluded if
that fails. The shift exists because two upstream series in this repo
(`ime_fund_lotus` versus the 30-fund cohort) are labelled one day apart — the
cohort changes on Sat–Wed, lotus on Fri–Tue.
"""

from __future__ import annotations

import pandas as pd

ROOT = None  # set by callers via path

FUNDS_FILE = "data/raw/tgju/ime_funds_all.parquet"
REF_FILE = "data/raw/tgju/geram18.parquet"

# Monday=0 ... Sunday=6 (pandas convention). The Iranian trading week is Sat–Wed.
SAT, SUN, MON, TUE, WED, THU, FRI = 5, 6, 0, 1, 2, 3, 4
CORE = (SAT, SUN, MON, TUE, WED)
WEEKEND = (THU, FRI)
DOW_FA = {SAT: "Sat", SUN: "Sun", MON: "Mon", TUE: "Tue",
          WED: "Wed", THU: "Thu", FRI: "Fri"}

# Excluded by rule 4: its price IS `gold_daily.csv::gold_irr` (90/94 exact,
# corr 1.0000), so its premium against a gold reference is identically 1.
EXCLUDE = {"ime_fund_ayar"}

# Merged as one instrument with a forced segment split at the ticker switch.
MERGE = {"ime_fund_rosegold": "ime_fund_rosegold_rosgold",
         "ime_fund_rosgold": "ime_fund_rosegold_rosgold"}
SWITCH_DATE = pd.Timestamp("2026-02-22")   # first rosgold row; rosegold ends 02-21


def load_raw(root: str = ".") -> pd.DataFrame:
    """Long frame: one row per (fund, date). Applies rule 4 (exclude, merge)."""
    d = pd.read_parquet(f"{root}/{FUNDS_FILE}")
    d = d.rename(columns={"fund": "fund_raw"})
    d["date"] = pd.to_datetime(d["date"])
    d = d[~d.fund_raw.isin(EXCLUDE)].copy()
    d["fund"] = d.fund_raw.map(lambda f: MERGE.get(f, f))
    # rosegold and rosgold are the same instrument under two tickers; their
    # windows are disjoint, so a plain concat is a contiguous series.
    d = (d.sort_values(["fund", "date"])
           .drop_duplicates(["fund", "date"], keep="last")
           .reset_index(drop=True))
    return d


def change_share_by_dow(d: pd.DataFrame) -> pd.DataFrame:
    """Share of rows whose close differs from the previous row, by weekday."""
    rows = []
    for f, g in d.groupby("fund", sort=True):
        g = g.sort_values("date")
        ch = g["close"].diff().ne(0)
        dow = g["date"].dt.dayofweek
        rec = {"fund": f, "n": len(g)}
        for k in (SAT, SUN, MON, TUE, WED, THU, FRI):
            m = dow == k
            rec[DOW_FA[k]] = float(ch[m].mean()) if m.any() else float("nan")
        rec["core"] = float(ch[dow.isin(CORE)].mean())
        rec["weekend"] = float(ch[dow.isin(WEEKEND)].mean())
        rows.append(rec)
    return pd.DataFrame(rows).set_index("fund")


# Included despite failing verification, on the owner's explicit instruction, and
# reported separately. `lotus` is Fri–Tue; after a +1 shift its Thursday change
# share is still 0.82 against 0.05 for the cohort, so the shift does not verify.
INCLUDE_UNVERIFIED = {"ime_fund_lotus"}

MIN_CHANGE_SHARE = 0.20     # below this a fund is dead, not mislabelled


def _profile(g: pd.DataFrame) -> dict[int, float]:
    """Share of sessions whose close changed, by weekday."""
    g = g.sort_values("date")
    d = g["close"].diff()
    ch = d.ne(0) & d.notna()
    dow = g["date"].dt.dayofweek
    return {k: (float(ch[dow == k].mean()) if (dow == k).any() else float("nan"))
            for k in range(7)}


def _is_satwed(p: dict[int, float]) -> bool:
    """All five core weekdays trade, and BOTH Thu and Fri are quiet.

    Comparing the mean of {Sat..Wed} against the mean of {Thu,Fri} is not enough:
    a Fri–Tue fund has a quiet Thursday and a busy Friday, so the two means can
    still order correctly while the calendar is wrong. The block has to be
    checked weekday by weekday.
    """
    core = [p[k] for k in CORE]
    if any(not (v == v) for v in core):        # NaN in the core block
        return False
    thu, fri = p[THU], p[FRI]
    if not (thu == thu and fri == fri):
        return False
    return min(core) > 0.50 and thu < 0.50 and fri < 0.50


def verify_calendar(d: pd.DataFrame) -> pd.DataFrame:
    """Rule 5, per fund: Sat–Wed / Fri–Tue+shift / excluded.

    A Fri–Tue profile is shifted one day and *re-verified on the shifted dates* —
    not accepted on the strength of the unshifted profile.
    """
    rows = []
    for f, g in d.groupby("fund", sort=True):
        p0 = _profile(g)
        if _is_satwed(p0):
            rows.append({"fund": f, "shift_days": 0, "verified": True,
                         "verdict": "Sat-Wed"})
            continue
        g1 = g.copy()
        g1["date"] = g1["date"] + pd.Timedelta(days=1)
        p1 = _profile(g1)
        if _is_satwed(p1):
            rows.append({"fund": f, "shift_days": 1, "verified": True,
                         "verdict": "Fri-Tue+1"})
            continue
        live = max([v for v in p0.values() if v == v], default=0.0)
        if live < MIN_CHANGE_SHARE:
            rows.append({"fund": f, "shift_days": 0, "verified": False,
                         "verdict": "excluded"})
        elif f in INCLUDE_UNVERIFIED:
            rows.append({"fund": f, "shift_days": 1, "verified": False,
                         "verdict": "Fri-Tue+1-unverified"})
        else:
            rows.append({"fund": f, "shift_days": 0, "verified": False,
                         "verdict": "excluded"})
    return pd.DataFrame(rows).set_index("fund")


def apply_calendar(d: pd.DataFrame, verdicts: pd.DataFrame) -> pd.DataFrame:
    """Shift dates where rule 5 requires it, then drop Thu/Fri rows."""
    frames = []
    for f, g in d.groupby("fund", sort=True):
        if f not in verdicts.index:
            continue
        v = verdicts.loc[f]
        if v["verdict"] == "excluded":
            continue
        g = g.copy()
        if v["shift_days"]:
            g["date"] = g["date"] + pd.Timedelta(days=int(v["shift_days"]))
        g["calendar_verified"] = bool(v["verified"])
        frames.append(g)
    if not frames:
        return pd.DataFrame(columns=list(d.columns) + ["calendar_verified"])
    d2 = pd.concat(frames, ignore_index=True)
    d2 = d2[~d2["date"].dt.dayofweek.isin(WEEKEND)].copy()      # sessions only
    return d2.sort_values(["fund", "date"]).reset_index(drop=True)


def attach_reference(d: pd.DataFrame, root: str = ".") -> pd.DataFrame:
    """Align 18k gold onto each fund's session dates.

    Reindexed to the union of session dates then forward-filled. Because the
    premium is built per segment, an ffill that carries across a segment
    boundary is harmless — the boundary is cut anyway.
    """
    ref = pd.read_parquet(f"{root}/{REF_FILE}")["close"].rename("gold18")
    ref.index = pd.to_datetime(ref.index)
    ref = ref[~ref.index.duplicated()].sort_index()
    idx = pd.DatetimeIndex(sorted(d["date"].unique()))
    ref_al = ref.reindex(idx).ffill()
    d = d.copy()
    d["gold18"] = d["date"].map(ref_al)
    return d


def forced_splits(fund: str) -> list[pd.Timestamp]:
    """Segment boundaries that the gap test cannot detect."""
    return [SWITCH_DATE] if fund == "ime_fund_rosegold_rosgold" else []


def sessions_summary(d: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for f, g in d.groupby("fund", sort=True):
        rows.append({"fund": f, "sessions": len(g),
                     "first": g["date"].min().date(), "last": g["date"].max().date(),
                     "verified": bool(g["calendar_verified"].iloc[0])})
    return pd.DataFrame(rows).set_index("fund")
