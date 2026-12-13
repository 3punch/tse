"""Data quality audit for the 5-minute bar store — the gate before any expansion.

Why this module exists
----------------------
`final_5min/<symbol>.parquet` files accumulated from three different pipelines
over two months (the research panel, `expand_universe.py`, ad-hoc pulls). Before
the universe grows from 34 to hundreds of names, we need to know which existing
files are *actually usable* and exactly why the rest are not. Guessing is what
produces silent garbage downstream: a symbol that looks fine in a chart but has
a four-month hole, a stale tail, or 1,000 zero-volume bars.

Four separate judgements, because they answer four different questions
----------------------------------------------------------------------
A single "ok/fail" verdict was the first design and it was wrong: it marked 20 of
34 symbols broken because 20-50 % of their 5-minute bars have an unchanged price.
In the Tehran market that is not corruption, it is illiquidity — an order book
with no trade inside a 5-minute bucket carries the last price forward. So this
module reports four independent axes and never collapses them prematurely:

    integrity   structural trust  — OHLC validity, duplicates, parse errors,
                                    unadjustable outliers, calendar gaps
    freshness   usable for LIVE decisions — how old is the last bar
    liquidity   filled / thin / illiquid — flat-bar and zero-volume share
    overall     a single label derived from all three, with the reason spelled out

A file can be `integrity=ok, freshness=stale` — perfect history for a backtest,
useless for a decision today. Collapsing that into "fail" throws away working data.

What it checks (per symbol, from the bars alone — no network)
-------------------------------------------------------------
    coverage        first/last bar, session count, rows, span in days
    freshness       days between the last bar and a reference date
    gaps            sessions missing from the market calendar inside the span,
                    grouped into consecutive runs (a run is consecutive in the
                    CALENDAR, not in the list of missing dates)
    zero_volume     share of bars with Volume == 0   -> liquidity input
    flat_close      share of bars whose OHLC are all identical -> liquidity input
    locked_sessions sessions where every bar is flat (limit lock or no trade)
    duplicates      repeated DateTime rows
    ohlc_violations High < Low, Close outside [Low, High], non-positive price
    outliers        |log return| above a threshold (default 30 %; TSE bands are
                    usually 5-10 %, so this catches un-adjusted corporate actions)
    bars_per_session median, plus truncated sessions

Design notes
------------
* The calendar is the authority for gaps. If `sessions.parquet` is missing we
  fall back to "weekdays of the symbol's own span", which is weaker and is
  flagged in the report so nobody mistakes it for a calendar check.
* Gaps only make sense when the calendar actually covers the span. A symbol whose
  history ends in 2021 is not "missing" 2026's sessions. The overlap between the
  symbol span and the calendar bounds is reported as `calendar_overlap_sessions`
  and gaps are only measured there.
* Nothing here writes to the parquet store. Auditing must never be able to damage
  the data it is judging.
* Every threshold lives in `THRESHOLDS` and is echoed into the report, so a
  verdict can always be traced back to a rule.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent

BARS_DIR = ROOT / "final_5min"
SESSIONS_PATH = ROOT / "data" / "interim" / "sessions.parquet"
REPORT_PATH = ROOT / "data" / "processed" / "data_quality.json"

# A session with fewer than this share of the median bar count is truncated.
# 0.5 is deliberately loose: short pre-holiday sessions are real.
TRUNCATED_SESSION_RATIO = 0.5

THRESHOLDS = {
    # --- freshness (days since the last bar) ---
    "fresh_days": 7,                 # <= this is fresh
    "stale_days": 60,                #  > this is stale
    # --- integrity ---
    "max_zero_volume_frac": 0.25,    # above: integrity suspect
    "max_outlier_rate": 0.05,        # above: integrity suspect
    "max_gap_run": 40,               # consecutive missing sessions above: suspect
    "min_sessions": 60,              # below: too thin to be useful
    "outlier_log_return": 0.30,      # |log ret| that counts as an outlier
    # --- liquidity (informational unless extreme) ---
    "illiquid_flat_frac": 0.40,      # flat bars above this: illiquid
    "thin_flat_frac": 0.15,          # flat bars above this: thin
}

COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount"]

VERDICT_ORDER = {"broken": 0, "stale": 1, "thin": 2, "usable": 3}


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------
def derive_calendar(bars_dir: Path | str | None = None) -> pd.DatetimeIndex:
    """Trading sessions as *observed* in the bar store.

    This is the best calendar available and it is strictly better than the
    stored one for this purpose. `sessions.parquet` covers 2025 only, so using it
    to judge files that span 2021-2026 reported a decade as "missing". The union
    of every symbol's session dates, however, is derived from the same source as
    the files being judged: a date on which no symbol in the store traded is not
    a trading session, and a date on which any symbol traded definitely is one.

    The known blind spot is a session where the entire market was closed but the
    data provider emitted bars anyway; the union would call it a session. That is
    the safe direction — it can only over-report coverage, never invent a gap.
    """
    d = Path(bars_dir) if bars_dir else BARS_DIR
    dates: set[pd.Timestamp] = set()
    for f in sorted(d.glob("*.parquet")):
        try:
            col = pd.read_parquet(f, columns=["DateTime"])["DateTime"]
        except Exception:                                        # noqa: BLE001
            continue
        dates.update(pd.DatetimeIndex(pd.to_datetime(col, errors="coerce")
                                      ).dropna().normalize().unique())
    return pd.DatetimeIndex(sorted(dates))


def load_calendar(path: Path | str | None = None,
                  bars_dir: Path | str | None = None) -> tuple[pd.DatetimeIndex, str]:
    """Trading sessions, plus the source used.

    Preference order:
      1. the stored `sessions.parquet`, when its bounds actually cover the store
      2. the calendar observed in the bar store (`derive_calendar`)
      3. weekdays — weakest, flagged as such

    The bounds check in (1) matters: a calendar that covers 10 % of the store's
    span is worse than no calendar at all, because it makes every file look
    gappy. Coverage is measured against the store, not against "today".
    """
    observed = derive_calendar(bars_dir)
    p = Path(path) if path else SESSIONS_PATH
    if p.exists():
        try:
            s = pd.read_parquet(p)
            if "is_trading_day" in s.columns:
                s = s[s["is_trading_day"].astype(bool)]
            idx = pd.DatetimeIndex(pd.to_datetime(s["session_date"])).normalize()
            idx = idx.drop_duplicates().sort_values()
            if len(idx) and len(observed):
                span = (observed[-1] - observed[0]).days or 1
                covered = (min(idx[-1], observed[-1]) - max(idx[0], observed[0])).days
                if covered / span > 0.9:
                    return idx, "calendar"
        except Exception:                                        # noqa: BLE001
            pass
    if len(observed):
        return observed, "observed"
    return pd.DatetimeIndex([]), "missing"


def _fallback_weekdays(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    if pd.isna(start) or pd.isna(end) or end < start:
        return pd.DatetimeIndex([])
    return pd.bdate_range(start.normalize(), end.normalize())


# --------------------------------------------------------------------------
# Per-symbol metrics
# --------------------------------------------------------------------------
@dataclass
class SymbolQuality:
    symbol: str
    # coverage
    rows: int = 0
    sessions: int = 0
    first: str | None = None
    last: str | None = None
    span_days: int = 0
    bars_per_session_median: float = 0.0
    truncated_sessions: int = 0
    # freshness
    stale_days: int | None = None
    fresh: bool = False
    # integrity
    duplicate_rows: int = 0
    ohlc_violations: int = 0
    outlier_returns: int = 0
    outlier_rate: float = 0.0
    missing_sessions: int = 0
    small_gaps: int = 0
    large_gaps: int = 0
    max_gap_run: int = 0
    gaps: list[dict] = field(default_factory=list)
    calendar_overlap_sessions: int = 0
    integrity: str = "ok"
    # liquidity
    zero_volume_frac: float = 0.0
    flat_close_frac: float = 0.0
    locked_sessions: int = 0
    locked_session_frac: float = 0.0
    liquidity: str = "filled"
    # rollup
    overall: str = "usable"
    reasons: list[str] = field(default_factory=list)
    integrity_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _gap_runs(missing: pd.DatetimeIndex, calendar: pd.DatetimeIndex) -> list[list[pd.Timestamp]]:
    """Group missing sessions into runs that are consecutive *in the calendar*.

    Two missing dates a month apart are two separate gaps of one session each,
    not one gap of two sessions. That distinction is the whole point of a gap
    metric, so adjacency is measured on calendar positions, not on dates.
    """
    if len(missing) == 0 or len(calendar) == 0:
        return []
    pos = np.unique(np.searchsorted(calendar.values, missing.values))
    breaks = np.nonzero(np.diff(pos) > 1)[0]
    starts = np.concatenate([[0], breaks + 1]).astype(int)
    ends = np.concatenate([breaks, [len(pos) - 1]]).astype(int)
    return [[calendar[int(p)].to_pydatetime() for p in pos[s:e + 1]]
            for s, e in zip(starts, ends)]


def audit_symbol(path: Path | str, *,
                 calendar: pd.DatetimeIndex | None = None,
                 reference: date | pd.Timestamp | None = None,
                 thresholds: dict | None = None) -> SymbolQuality:
    """Audit one bar file. Never raises for bad data — the fields carry it."""
    th = {**THRESHOLDS, **(thresholds or {})}
    p = Path(path)
    q = SymbolQuality(symbol=p.stem)
    try:
        df = pd.read_parquet(p, columns=COLS)
    except Exception as e:                                       # noqa: BLE001
        q.integrity = q.overall = "broken"
        q.reasons = q.integrity_reasons = [f"unreadable: {type(e).__name__}: {e}"]
        return q

    if df.empty:
        q.integrity = q.overall = "broken"
        q.reasons = q.integrity_reasons = ["file is empty"]
        return q

    df["DateTime"] = pd.to_datetime(df["DateTime"], errors="coerce")
    df = df.dropna(subset=["DateTime"])
    if df.empty:
        q.integrity = q.overall = "broken"
        q.reasons = q.integrity_reasons = ["no parseable DateTime"]
        return q

    df = df.sort_values("DateTime")
    dup_mask = df["DateTime"].duplicated(keep="last")
    q.duplicate_rows = int(dup_mask.sum())
    if q.duplicate_rows:
        df = df[~dup_mask]
    q.rows = len(df)

    q.first = str(df["DateTime"].min())
    q.last = str(df["DateTime"].max())
    q.span_days = int((df["DateTime"].max() - df["DateTime"].min()).days)
    session_idx = pd.DatetimeIndex(df["DateTime"]).normalize().unique().sort_values()
    q.sessions = int(len(session_idx))

    # ---- freshness ------------------------------------------------------
    ref = pd.Timestamp(reference) if reference is not None else pd.Timestamp.today()
    q.stale_days = int((ref.normalize() - pd.Timestamp(q.last).normalize()).days)
    q.fresh = q.stale_days <= th["fresh_days"]

    # ---- liquidity ------------------------------------------------------
    vol = pd.to_numeric(df["Volume"], errors="coerce").fillna(0)
    q.zero_volume_frac = round(float((vol <= 0).mean()), 4)

    o, h, l, c = (pd.to_numeric(df[k], errors="coerce")
                  for k in ("Open", "High", "Low", "Close"))
    all_same = (o == h) & (h == l) & (l == c)
    all_same = all_same.fillna(False)
    q.flat_close_frac = round(float(all_same.mean()), 4)

    # A "locked session" is one where every single bar is flat: the instrument
    # hit a limit and stopped moving, or nothing traded at all. That is a real
    # market state, not a data defect, so it is measured separately.
    per_session = all_same.groupby(
        pd.DatetimeIndex(df["DateTime"]).normalize()).mean()
    q.locked_sessions = int((per_session >= 0.999).sum())
    q.locked_session_frac = round(float(q.locked_sessions / len(per_session)), 4) \
        if len(per_session) else 0.0

    bars_per_session = pd.DatetimeIndex(df["DateTime"]).normalize().value_counts()
    med = float(bars_per_session.median()) if len(bars_per_session) else 0.0
    q.bars_per_session_median = round(med, 1)
    if med > 0:
        q.truncated_sessions = int((bars_per_session < med * TRUNCATED_SESSION_RATIO).sum())

    if q.flat_close_frac > th["illiquid_flat_frac"]:
        q.liquidity = "illiquid"
    elif q.flat_close_frac > th["thin_flat_frac"]:
        q.liquidity = "thin"

    # ---- integrity: OHLC and outliers ------------------------------------
    bad = (
        ((h < l) & h.notna() & l.notna())
        | ((c > h) & c.notna() & h.notna())
        | ((c < l) & c.notna() & l.notna())
        | (o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)
    )
    q.ohlc_violations = int(bad.fillna(False).sum())

    with np.errstate(divide="ignore", invalid="ignore"):
        ret = np.log(c.astype("float64") / c.shift(1).astype("float64"))
    ret = ret.replace([np.inf, -np.inf], np.nan).dropna()
    q.outlier_returns = int((ret.abs() > th["outlier_log_return"]).sum())
    q.outlier_rate = round(float(q.outlier_returns / len(ret)), 5) if len(ret) else 0.0

    # ---- integrity: calendar gaps ---------------------------------------
    cal = calendar if calendar is not None else pd.DatetimeIndex([])
    if len(cal) == 0:
        cal = _fallback_weekdays(pd.Timestamp(q.first), pd.Timestamp(q.last))
    in_span = cal[(cal >= pd.Timestamp(q.first).normalize())
                  & (cal <= pd.Timestamp(q.last).normalize())]
    q.calendar_overlap_sessions = int(len(in_span))
    missing = in_span.difference(session_idx)
    q.missing_sessions = int(len(missing))
    runs = _gap_runs(missing, in_span)
    q.max_gap_run = max((len(r) for r in runs), default=0)
    q.small_gaps = sum(1 for r in runs if len(r) <= 3)
    q.large_gaps = sum(1 for r in runs if len(r) > 3)
    q.gaps = [{"start": str(r[0].date()), "end": str(r[-1].date()),
               "sessions": len(r)} for r in sorted(runs, key=len, reverse=True)[:20]]

    # ---- integrity verdict ----------------------------------------------
    reasons: list[str] = []
    if q.sessions < th["min_sessions"]:
        reasons.append(f"تنها {q.sessions} جلسه (کمتر از {th['min_sessions']})")
    if q.zero_volume_frac > th["max_zero_volume_frac"]:
        reasons.append(f"{q.zero_volume_frac:.1%} حجم صفر")
    if q.outlier_rate > th["max_outlier_rate"]:
        reasons.append(f"{q.outlier_rate:.2%} بازده پرت (>"
                       f"{th['outlier_log_return']:.0%} در یک کندل)")
    if q.max_gap_run > th["max_gap_run"]:
        reasons.append(f"شکاف {q.max_gap_run} جلسه ای در داده")
    if q.ohlc_violations:
        reasons.append(f"{q.ohlc_violations} ردیف با OHLC نامعتبر")
    if q.duplicate_rows:
        reasons.append(f"{q.duplicate_rows} ردیف تکراری (حذف شد)")
    q.integrity_reasons = reasons
    q.integrity = "broken" if reasons else "ok"

    # ---- overall ---------------------------------------------------------
    # Order matters: a structurally broken file is broken no matter how recent.
    if q.integrity == "broken":
        q.overall = "broken"
    elif not q.fresh and q.stale_days > th["stale_days"]:
        q.overall = "stale"
    elif not q.fresh:
        # slightly old: fine for history, not for today's decision
        q.overall = "stale"
    elif q.liquidity == "illiquid":
        q.overall = "thin"
    else:
        q.overall = "usable"

    q.reasons = list(reasons)
    if not q.fresh:
        q.reasons.insert(0, f"آخرین کندل {q.stale_days} روز پیش")
    if q.liquidity == "illiquid":
        q.reasons.append(f"{q.flat_close_frac:.1%} کندل بدون تغییر قیمت "
                         f"({q.locked_sessions} جلسهٔ قفل)")
    elif q.liquidity == "thin":
        q.reasons.append(f"{q.flat_close_frac:.1%} کندل بدون تغییر قیمت")
    return q


# --------------------------------------------------------------------------
# Batch
# --------------------------------------------------------------------------
def audit_store(bars_dir: Path | str | None = None, *,
                symbols: Iterable[str] | None = None,
                calendar_path: Path | str | None = None,
                reference: date | pd.Timestamp | None = None,
                thresholds: dict | None = None) -> dict[str, Any]:
    """Audit every file in the store, or the requested symbols."""
    d = Path(bars_dir) if bars_dir else BARS_DIR
    cal, cal_source = load_calendar(calendar_path, d)
    files = sorted(d.glob("*.parquet"))
    if symbols is not None:
        want = set(symbols)
        files = [f for f in files if f.stem in want]

    results = [audit_symbol(f, calendar=cal, reference=reference,
                            thresholds=thresholds) for f in files]
    overall = {"usable": 0, "thin": 0, "stale": 0, "broken": 0}
    integrity = {"ok": 0, "broken": 0}
    for r in results:
        overall[r.overall] = overall.get(r.overall, 0) + 1
        integrity[r.integrity] += 1

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "bars_dir": str(d),
        "calendar_source": cal_source,
        "calendar_sessions": int(len(cal)),
        "calendar_bounds": ([str(cal[0].date()), str(cal[-1].date())]
                            if len(cal) else None),
        "reference_date": (str(pd.Timestamp(reference).date()) if reference
                           else str(pd.Timestamp.today().date())),
        "thresholds": {**THRESHOLDS, **(thresholds or {})},
        "summary": {
            "symbols": len(results),
            "overall": overall,
            "integrity": integrity,
            "total_rows": sum(r.rows for r in results),
            "fresh": sum(1 for r in results if r.fresh),
        },
        "symbols": {r.symbol: r.to_dict() for r in results},
    }


def write_report(report: dict, path: Path | str | None = None) -> Path:
    out = Path(path) if path else REPORT_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    return out


def format_table(report: dict) -> str:
    """Plain-text table for the terminal."""
    rows = sorted(report["symbols"].values(),
                  key=lambda r: (VERDICT_ORDER.get(r["overall"], 9),
                                 r["symbol"]))
    head = (f"{'symbol':<10}{'overall':<10}{'sess':>6}{'rows':>8}"
            f"{'stale':>7}{'gap':>6}{'zvol':>7}{'flat':>7}{'lock':>6}{'outl':>7}")
    lines = [head, "-" * len(head)]
    for r in rows:
        lines.append(
            f"{r['symbol']:<10}{r['overall']:<10}{r['sessions']:>6}{r['rows']:>8}"
            f"{(r['stale_days'] if r['stale_days'] is not None else -1):>7}"
            f"{r['max_gap_run']:>6}{r['zero_volume_frac']:>7.1%}"
            f"{r['flat_close_frac']:>7.1%}{r['locked_sessions']:>6}"
            f"{r['outlier_rate']:>7.2%}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        description="Audit the 5-minute bar store and report per-symbol quality.")
    ap.add_argument("--bars-dir", default=None,
                    help="bar directory (default: final_5min/)")
    ap.add_argument("--symbols", nargs="*", default=None,
                    help="only these symbols")
    ap.add_argument("--calendar", default=None, help="sessions.parquet path")
    ap.add_argument("--reference-date", default=None,
                    help="YYYY-MM-DD for staleness (default: today). Fix it for "
                         "a reproducible report.")
    ap.add_argument("--min-sessions", type=int, default=None,
                    help=f"minimum sessions before a file counts as broken "
                         f"(default {THRESHOLDS['min_sessions']})")
    ap.add_argument("--out", default=None, help="JSON report path")
    ap.add_argument("--json", action="store_true", help="print JSON, not a table")
    a = ap.parse_args(argv)

    ref = pd.Timestamp(a.reference_date) if a.reference_date else None
    th = {"min_sessions": a.min_sessions} if a.min_sessions is not None else None
    report = audit_store(a.bars_dir, symbols=a.symbols,
                         calendar_path=a.calendar, reference=ref, thresholds=th)
    if a.out or not a.json:
        write_report(report, a.out)
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_table(report))
        s = report["summary"]
        o = s["overall"]
        print(f"\n{s['symbols']} نماد · usable={o['usable']} thin={o['thin']} "
              f"stale={o['stale']} broken={o['broken']} · "
              f"{s['total_rows']:,} ردیف · تقویم: {report['calendar_source']} "
              f"{report['calendar_bounds']}")
        print(f"گزارش: {a.out or REPORT_PATH}")
    # Non-zero exit only for structurally broken files: staleness is expected
    # until the refresh step runs, so it must not fail a CI gate on its own.
    return 0 if report["summary"]["overall"]["broken"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
