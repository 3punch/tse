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
import time
from pathlib import Path

import pandas as pd

from live import db
from live.config import INS_CODES, NEW_SYMBOLS, ROOT
from live.sources import tsetmc
import logging

log = logging.getLogger(__name__)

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
                log.info(f"bars_daily complete: {before:,} rows; nothing to do")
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
        log.info(f"panel {len(panel):,} rows | missing {len(missing):,} | "
              f"inserted {out['inserted']:,} | bars_daily {after:,} rows, "
              f"{sessions:,} sessions ({rng[0]} .. {rng[1]})")
        if remaining:
            log.warning(f"  WARNING: {remaining:,} pairs still missing")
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
        log.info(f"watch backfill: {len(symbols_done)}/{len(NEW_SYMBOLS)} symbols, "
              f"{inserted:,} new daily bars")
    return out


def refresh_recent(days: int = 60, verbose: bool = True, *,
                   db_path: Path | str | None = None) -> dict:
    """Top up `bars_daily` from TSETMC through the latest published session.

    The research panel ends in 2026-09-23; backfill_watch uses 5-minute files
    that can be older. Symbol charts must still show the newest prices, so this
    fetches the last `days` official daily bars for every instrument we track,
    using the same field mapping as the collector. It is idempotent and never
    touches `orders`, `fills`, `positions` or the research panel files.
    """
    days = max(30, min(300, int(days)))
    db.init(db_path) if db_path else db.init()
    connect = (lambda: db.connect(db_path)) if db_path else db.connect
    with connect() as con:
        instruments = con.execute(
            "SELECT ins_code, symbol FROM instruments ORDER BY symbol").fetchall()
    updated, failed, inserted = 0, [], 0
    for row in instruments:
        ins = str(row["ins_code"])
        try:
            bars = tsetmc.daily(ins, days)
        except Exception as exc:                                  # noqa: BLE001
            failed.append(f"{row['symbol']}: {type(exc).__name__}")
            continue
        if not bars:
            continue
        with connect() as con:
            for b in bars:
                day = int(b.get("d_even") or 0)
                close = b.get("close")
                if not day or close is None:
                    continue
                cur = con.execute(
                    "INSERT OR REPLACE INTO bars_daily "
                    "(ins_code,d_even,open,high,low,close,ref,last_price,"
                    " volume,value,trade_count) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (ins, day, b.get("open"), b.get("high"), b.get("low"),
                     close, b.get("ref"), b.get("last_price"), b.get("volume"),
                     b.get("value"), b.get("trade_count")))
                inserted += cur.rowcount if cur.rowcount > 0 else 0
        updated += 1
        time.sleep(0.12)
    today = 0
    with connect() as con:
        # The daily endpoint publishes official close only after the session.
        # During trading hours the newest quote is still the best measured
        # price for today, so make one same-day bar from it. Never overwrite
        # an official daily row.
        for row in instruments:
            ins = str(row["ins_code"])
            q = con.execute(
                "SELECT d_even,open,high,low,close,last,ref,volume,value,"
                "trade_count FROM quotes WHERE ins_code=? "
                "ORDER BY d_even DESC, h_even DESC LIMIT 1", (ins,)).fetchone()
            if not q or not q["d_even"] or not q["last"]:
                continue
            have = con.execute(
                "SELECT 1 FROM bars_daily WHERE ins_code=? AND d_even=?",
                (ins, int(q["d_even"]))).fetchone()
            if have:
                continue
            last = float(q["last"])
            # A pre-open quote carries no traded volume and its `ref` is the
            # last price copied by the exchange, not the previous close. Using
            # it as `ref` made every name read 0% and zero rials in breadth.
            # Never write a same-day bar from such a snapshot.
            if not (float(q["volume"] or 0) > 0 or
                    float(q["trade_count"] or 0) > 0):
                continue
            base = float(q["ref"] or 0)
            if base <= 0 or abs(base - last) < 1e-9:
                prior = con.execute(
                    "SELECT close FROM bars_daily WHERE ins_code=? AND d_even<? "
                    "ORDER BY d_even DESC LIMIT 1", (ins, int(q["d_even"]))).fetchone()
                if prior and prior["close"]:
                    base = float(prior["close"])
            if base <= 0 or abs(base - last) < 1e-9:
                continue
            con.execute(
                "INSERT OR IGNORE INTO bars_daily "
                "(ins_code,d_even,open,high,low,close,ref,last_price,"
                " volume,value,trade_count) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ins, int(q["d_even"]),
                 float(q["open"]) if q["open"] and q["open"] > 0 else last,
                 float(q["high"]) if q["high"] and q["high"] > 0 else last,
                 float(q["low"]) if q["low"] and q["low"] > 0 else last,
                 last, base, last, q["volume"], q["value"], q["trade_count"]))
            today += 1
        latest = con.execute("SELECT MAX(d_even) FROM bars_daily").fetchone()[0]
    out = {"ok": updated > 0, "symbols": updated, "failed": failed,
           "bars_written": inserted, "today_bars": today,
           "latest_session": latest, "days": days}
    if verbose:
        log.info(f"refresh: {updated}/{len(instruments)} symbols, "
              f"{inserted:,} bars written, {today} same-day bars, latest {latest}")
        if failed:
            log.warning("  failed: " + ", ".join(failed[:8]))
    return out


if __name__ == "__main__":
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--refresh", action="store_true",
                    help="top up daily bars from TSETMC through today")
    ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args()
    if a.refresh:
        refresh_recent(days=a.days)
    else:
        backfill(force=a.force)
