"""Backfill `bars_daily` from the research panel, so symbol charts have history.

The live collector only started writing daily bars on 2026-09-13 — 30 sessions.
A per-symbol tab with a chart needs the full 1,256-session history that already
exists in `data/processed/panel_v2.parquet` (2021-03-27 .. 2026-09-23).

Design choices, each deliberate:

* `INSERT OR IGNORE`, not upsert. Live collector rows carry a real `last_price`
  (pDrCotVal) that the panel does not have. Never overwrite measured live data
  with research data.
* `last_price` is left NULL on backfilled rows. `live/scorer.py` already does
  `last_price.fillna(close)`, so scoring still works and stays identical to the
  research panel, which is built on `close`.
* `d_even` is the exchange's YYYYMMDD integer, matching the collector.
* The panel has NO ins_code column, so real codes come from `config.INS_CODES`
  and `instruments` rows are seeded on a fresh database. Without this a clean
  checkout silently gets no charts at all.
* Completeness is checked by comparing the exact (ins_code, d_even) pairs the
  panel requires against what is stored — not by a row-count threshold. A
  partial backfill therefore resumes instead of sticking forever.

    python -m live.history            # one-off
    python -m live.history --force    # re-attempt every pair
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from live import db
from live.config import INS_CODES, NEW_SYMBOLS, ROOT

PANEL = ROOT / "data" / "processed" / "panel_v2.parquet"

COLS = ["ins_code", "d_even", "open", "high", "low", "close", "ref",
        "volume", "value", "trade_count", "last_price"]

INSERT = f"""
INSERT OR IGNORE INTO bars_daily ({', '.join(COLS)})
VALUES ({', '.join('?' for _ in COLS)})
"""


def backfill(force: bool = False, verbose: bool = True, *,
             db_path: Path | str | None = None,
             panel_path: Path | str | None = None) -> dict:
    """Idempotent backfill. `db_path`/`panel_path` make tests hermetic."""
    panel_file = Path(panel_path) if panel_path else PANEL
    if not panel_file.exists():
        return {"ok": False, "error": f"panel not found: {panel_file}"}

    connect = (lambda: db.connect(db_path)) if db_path else db.connect

    # `db.connect()` binds its default at import time, so callers that need a
    # different database (tests, a fresh checkout) must pass it explicitly.
    db.init(db_path) if db_path else db.init()
    with connect() as con:
        ins = dict(INS_CODES)
        # Real rows from the live collector take precedence if they exist.
        for r in con.execute("SELECT symbol, ins_code FROM instruments"):
            ins[r["symbol"]] = r["ins_code"]

    panel = pd.read_parquet(panel_file)
    panel["session_date"] = pd.to_datetime(panel["session_date"])
    panel["d_even"] = panel["session_date"].dt.strftime("%Y%m%d").astype(int)

    missing_symbols = sorted(set(panel["symbol"]) - set(ins))
    if missing_symbols:
        return {"ok": False, "error": "no ins_code for symbols",
                "missing": missing_symbols}

    panel["ins_code"] = panel["symbol"].map(ins)
    need = set(zip(panel["ins_code"].astype(str), panel["d_even"].astype(int)))

    with connect() as con:
        # db.connect() sets row_factory=sqlite3.Row; Row objects do not compare
        # equal to plain tuples, so materialise (str, int) pairs explicitly.
        have = {(str(r[0]), int(r[1])) for r in con.execute(
            "SELECT CAST(ins_code AS TEXT), d_even FROM bars_daily")}
        missing = need - have
        before = len(have)

        if not force and not missing:
            if verbose:
                print(f"bars_daily complete: {before:,} rows; nothing to do")
            return {"ok": True, "skipped": True, "rows_before": before,
                    "rows_after": before, "missing": 0}

        # Seed instruments BEFORE bars so a fresh database can join symbols.
        for sym, code in ins.items():
            con.execute(
                "INSERT OR IGNORE INTO instruments (ins_code, symbol, name) "
                "VALUES (?,?,NULL)", (code, sym))

        target = need if force else missing
        target_set = {(str(c), int(d)) for c, d in target}
        rows = []
        for r in panel.itertuples(index=False):
            key = (str(r.ins_code), int(r.d_even))
            if key not in target_set:
                continue
            rows.append((
                r.ins_code, int(r.d_even),
                float(r.open), float(r.high), float(r.low), float(r.close),
                float(r.ref) if pd.notna(r.ref) else None,
                float(r.volume), float(r.value), float(r.trade_count),
                None,                      # last_price -> falls back to close
            ))
        con.executemany(INSERT, rows)
        after = con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0]
        rng = con.execute("SELECT MIN(d_even), MAX(d_even) FROM bars_daily").fetchone()
        sessions = con.execute(
            "SELECT COUNT(DISTINCT d_even) FROM bars_daily").fetchone()[0]
        instruments = con.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]

    # Verify: a partial backfill must not report success unless it completed.
    # `have` also contains live-collector rows outside `need`, so only count
    # the required pairs that remain absent.
    remaining = len(need - (have | target_set))
    out = {"ok": remaining == 0, "skipped": False,
           "rows_in_panel": len(panel), "candidates": len(rows),
           "inserted": after - before, "rows_before": before,
           "rows_after": after, "missing_before": len(missing),
           "missing_after": remaining, "date_range": list(rng),
           "sessions": sessions, "instruments": instruments}
    if verbose:
        print(f"panel {len(panel):,} rows | missing {len(missing):,} | "
              f"inserted {out['inserted']:,} | bars_daily {after:,} rows, "
              f"{sessions:,} sessions ({rng[0]} .. {rng[1]})")
        if remaining:
            print(f"  WARNING: {remaining:,} pairs still missing")
    return out


def backfill_watch(verbose: bool = True, *, db_path: Path | str | None = None,
                   watch_dir: Path | str | None = None) -> dict:
    """Seed bars_daily for NEW_SYMBOLS from their downloaded 5-min files.

    The 20-name research panel is untouched. This only gives the expanded live
    watch universe enough daily history for charts and the momentum scorer.
    """
    import sys
    source_dir = Path(watch_dir) if watch_dir else ROOT / "final_5min"
    sys.path.insert(0, str(ROOT / "scripts"))
    import phase1_features as p1

    connect = (lambda: db.connect(db_path)) if db_path else db.connect
    db.init(db_path) if db_path else db.init()
    inserted = 0
    symbols_done = []
    with connect() as con:
        for sym in NEW_SYMBOLS:
            f = source_dir / f"{sym}.parquet"
            if not f.exists():
                continue
            con.execute(
                "INSERT OR IGNORE INTO instruments (ins_code, symbol, name) "
                "VALUES (?,?,NULL)", (INS_CODES[sym], sym))
            daily = p1.daily_from_bars(str(f))
            rows = []
            for date, r in daily.iterrows():
                rows.append((
                    INS_CODES[sym], int(date.strftime("%Y%m%d")),
                    float(r["open"]), float(r["high"]), float(r["low"]),
                    float(r["close"]), float(r["vwap"]) if pd.notna(r["vwap"]) else None,
                    float(r["volume"]), float(r["value"]),
                    float(r["trade_count"]), None,
                ))
            if rows:
                before = con.total_changes
                con.executemany(INSERT, rows)
                inserted += con.total_changes - before
                symbols_done.append(sym)
    out = {"ok": True, "symbols": symbols_done, "inserted": inserted,
           "expected_symbols": len(NEW_SYMBOLS)}
    if verbose:
        print(f"watch backfill: {len(symbols_done)}/{len(NEW_SYMBOLS)} symbols, "
              f"{inserted:,} new daily bars")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    backfill(force=a.force)
