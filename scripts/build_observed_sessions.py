"""Derive observed sessions from the bar store -> `live/calendar_ir.json`.

Why this exists
---------------
`live/calendar_ir.py` can predict whether a day *should* be open. Only the data
can say whether it *was*. This script extracts that second layer and records
the disagreements, so the calendar is auditable instead of asserted.

Output (committed, small):
    first / last        the window the store covers
    quorum              the share of listed symbols needed to call a session
    closed              {date: {traded, why}} for weekday dates with no session
    open_on_holiday     {date: why} where a session happened on a holiday
    summary             counts by reason, for the UI and for regression tests

The `why` labels are derived, not hand-written:

    quorum_not_met      fewer than `quorum` of listed symbols traded
    no_bars             nobody traded at all -- a full closure
    (holiday name)      comes from the calendar, and is attached downstream

A note on the 2026 anomaly: at the end of the store, the 20-name research panel
stops on 2026-09-23 while the added symbols run to 2026-11-24. Quorum is taken
against the symbols that actually have bars spanning that date, not against all
34, otherwise every late date would look like a 20-symbol crash.

Usage
-----
    python scripts/build_observed_sessions.py [--bars-dir final_5min] [--check]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "live" / "calendar_ir.json"

TRADING_WEEKDAYS = frozenset({5, 6, 0, 1, 2})   # Sat..Wed, python weekday()
QUORUM = 0.5


def _load(bars_dir: Path) -> dict[str, pd.DataFrame]:
    import pyarrow.parquet as pq

    out: dict[str, pd.DataFrame] = {}
    for f in sorted(bars_dir.glob("*.parquet")):
        try:
            df = pq.read_table(f, columns=["DateTime", "Volume"]).to_pandas()
        except Exception as exc:                      # noqa: BLE001 — report, don't crash
            print(f"skip {f.name}: {exc}", file=sys.stderr)
            continue
        if len(df):
            out[f.stem] = df
    return out


def build(bars_dir: Path, quorum: float = QUORUM) -> dict:
    frames = _load(bars_dir)
    if not frames:
        raise SystemExit(f"no parquet files under {bars_dir}")

    traded: dict[dt.date, set[str]] = {}
    listed: dict[dt.date, set[str]] = {}
    for sym, df in frames.items():
        clock = df["DateTime"]
        # `listed` spans the symbol's whole stored window; `traded` only the
        # days it actually printed volume.
        for day in pd.date_range(clock.min().date(), clock.max().date(),
                                 freq="D").date:
            listed.setdefault(day, set()).add(sym)
        live = df[df["Volume"] > 0]
        for day in set(live["DateTime"].dt.date):
            traded.setdefault(day, set()).add(sym)

    first, last = min(traded), max(traded)
    span = pd.date_range(first, last, freq="D").date

    # Pass 1: every weekday that fails quorum, with why it failed.
    failing: dict[dt.date, dict] = {}
    sessions: list[str] = []
    for day in span:
        if day.weekday() not in TRADING_WEEKDAYS:
            continue
        have = traded.get(day, set())
        need = max(1, round(quorum * len(listed.get(day, ()))))
        if len(have) >= need:
            sessions.append(day.isoformat())
            continue
        failing[day] = {
            "traded": len(have),
            "listed": len(listed.get(day, ())),
            "need": need,
            "why": "no_bars" if not have else "quorum_not_met",
        }

    # Pass 2: a closure or a hole in the store?
    #
    # The bar store has two different ways of showing a non-session, and they
    # mean opposite things:
    #
    #   zero trades            the market was shut. 2025-06-14 -> 06-25 is 10
    #                          consecutive zero-trade weekdays, a real shutdown.
    #   a stray symbol trades  the store is missing data. The 2026 window has
    #                          one 34-session run where only عیار (the gold
    #                          sleeve) printed, and فولاد alone is missing 161
    #                          consecutive days there.
    #
    # Duration alone cannot tell these apart -- both runs are long. "Nobody at
    # all traded" can. So a weekday with zero trades is a closure; a weekday
    # where one or two symbols printed but the quorum was missed is a data gap.
    # Calling the second kind "the market was closed" would state a fact the
    # data does not support, and it would hide a real hole in the store.
    closed: dict[str, dict] = {}
    gaps: dict[str, dict] = {}
    for day, row in failing.items():
        if row["traded"] == 0:
            closed[day.isoformat()] = row
        else:
            gaps[day.isoformat()] = {**row, "why": "suspect_data_gap"}

    # Disagreements with the holiday table, which is what makes the two-layer
    # design visible rather than theoretical.
    sys.path.insert(0, str(ROOT))
    from live.calendar_ir import all_holidays

    hol = {d.isoformat(): n for d, n in all_holidays().items()}
    open_on_holiday = {}
    for iso in sessions:
        if iso in hol:
            open_on_holiday[iso] = (f"{hol[iso]} — ولی "
                                    f"{len(traded[dt.date.fromisoformat(iso)])} "
                                    "نماد معامله کردند")
    holiday_closures = {iso: hol[iso] for iso in closed if iso in hol}
    unexplained = [iso for iso in sorted(closed) if iso not in hol]

    return {
        "_comment": ("Observed sessions derived from the bar store by "
                     "scripts/build_observed_sessions.py. Read by "
                     "live/calendar_ir.py; do not hand-edit."),
        "generated_by": "scripts/build_observed_sessions.py",
        "bars_dir": bars_dir.name,
        "symbols": len(frames),
        "quorum": quorum,
        "first": first.isoformat(),
        "last": last.isoformat(),
        "summary": {
            "sessions": len(sessions),
            "closed": len(closed),
            "closed_on_known_holiday": len(holiday_closures),
            "closed_unexplained": len(unexplained),
            "open_on_holiday": len(open_on_holiday),
            "suspect_data_gaps": len(gaps),
        },
        "closed": closed,
        "unexplained_closures": unexplained,
        "suspect_data_gaps": gaps,
        "open_on_holiday": open_on_holiday,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bars-dir", default=str(ROOT / "final_5min"))
    ap.add_argument("--quorum", type=float, default=QUORUM)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)

    built = build(Path(args.bars_dir), args.quorum)
    text = json.dumps(built, ensure_ascii=False, indent=1) + "\n"

    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is stale — rerun without --check", file=sys.stderr)
            return 1
        print(f"{OUT} is up to date")
        return 0

    OUT.write_text(text, encoding="utf-8")
    s = built["summary"]
    print(f"wrote {OUT.relative_to(ROOT)}: {s['sessions']} sessions, "
          f"{s['closed']} closed ({s['closed_unexplained']} unexplained), "
          f"{s['open_on_holiday']} open-on-holiday")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
