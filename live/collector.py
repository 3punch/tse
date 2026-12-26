"""Data collector: polls the market every POLL_SECONDS and writes to SQLite.

Runs as a plain loop so it can sit on a small always-on box. It does not import
the model, does not score, does not decide — collection and decision-making are
separated deliberately, so a crash in the engine never creates a gap in the
price history.

    python -m live.collector            # loop forever
    python -m live.collector --once     # one snapshot, then exit
    python -m live.collector --backfill 60   # 60 daily bars per symbol
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime

from live import db
from live.config import POLL_SECONDS, UNIVERSE
from live.sources import tsetmc
import logging

log = logging.getLogger(__name__)


def _ins_code(con, symbol: str) -> str | None:
    row = con.execute("SELECT ins_code FROM instruments WHERE symbol = ?",
                      (symbol,)).fetchone()
    return row["ins_code"] if row else None


def collect_once(verbose: bool = True) -> tuple[int, int]:
    """One snapshot of the universe. Returns (ok, errors)."""
    t0 = time.time()
    # Reuse insCodes already in the DB: the name->code lookup is the slow part
    # of each cycle (16 KB search response per symbol) and never changes.
    with db.connect() as con:
        cache = {r["symbol"]: r["ins_code"]
                 for r in con.execute("SELECT symbol, ins_code FROM instruments")}
    rows = tsetmc.snapshot(UNIVERSE, ins_codes=cache)
    ok = err = 0
    with db.session() as con:
        for r in rows:
            sym = r["symbol"]
            if "error" in r:
                err += 1
                if verbose:
                    log.warning(f"  {sym:10s} ERROR {r['error'][:60]}")
                continue
            con.execute(
                "INSERT INTO instruments (ins_code, symbol, name, last_seen) "
                "VALUES (?,?,?,datetime('now')) "
                "ON CONFLICT(ins_code) DO UPDATE SET last_seen=excluded.last_seen",
                (r["ins_code"], sym, r.get("name")),
            )
            try:
                con.execute(
                    "INSERT OR IGNORE INTO quotes "
                    "(ins_code,d_even,h_even,open,high,low,close,last,ref,"
                    " volume,value,trade_count,state) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r["ins_code"], int(r["d_even"] or 0), int(r["h_even"] or 0),
                     r["open"], r["high"], r["low"], r["close"], r["last"],
                     r["ref"], r["volume"], r["value"], r["trade_count"],
                     r["state"]),
                )
                ok += 1
            except Exception as e:                                # noqa: BLE001
                err += 1
                if verbose:
                    log.warning(f"  {sym:10s} DB ERROR {type(e).__name__}: {e}")
        con.execute(
            # started_at is passed explicitly: the table was created before the
            # localtime fix, so its stored DEFAULT is still UTC and would write
            # times 3.5 h in the past. Changing the DEFAULT of an existing SQLite
            # table is not possible without a rebuild, so override it here.
            "INSERT INTO collect_log (started_at, elapsed_s, n_ok, n_err) "
            "VALUES (datetime('now','localtime'),?,?,?)",
            (round(time.time() - t0, 2), ok, err),
        )
    if verbose:
        log.info(f"  {ok} quotes stored, {err} errors, {time.time() - t0:.1f}s")
    return ok, err


def backfill(n_days: int = 60) -> None:
    """Pull n daily bars per symbol. Safe to re-run: primary key dedupes."""
    total = 0
    with db.session() as con:
        for sym in UNIVERSE:
            ins = _ins_code(con, sym)
            if ins is None:
                inst = tsetmc.resolve(sym)
                ins = str(inst["insCode"])
                con.execute(
                    "INSERT INTO instruments (ins_code, symbol, name, last_seen) "
                    "VALUES (?,?,?,datetime('now')) "
                    "ON CONFLICT(ins_code) DO UPDATE SET last_seen=excluded.last_seen",
                    (ins, sym, inst.get("lVal30")),
                )
            try:
                bars = tsetmc.daily(ins, n_days)
            except Exception as e:                                # noqa: BLE001
                print(f"  {sym:10s} FAIL {type(e).__name__}: {str(e)[:50]}")
                continue
            for b in bars:
                con.execute(
                    "INSERT OR REPLACE INTO bars_daily "
                    "(ins_code,d_even,open,high,low,close,ref,last_price,"
                    " volume,value,trade_count) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (b["ins_code"], int(b["d_even"] or 0), b["open"], b["high"],
                     b["low"], b["close"], b["ref"], b.get("last_price"),
                     b["volume"], b["value"], b["trade_count"]),
                )
            total += len(bars)
            print(f"  {sym:10s} {len(bars):3d} bars")
            time.sleep(0.15)
    print(f"\n{total} daily bars stored")


def status() -> None:
    with db.connect() as con:
        for label, sql in [
            ("instruments", "SELECT COUNT(*) FROM instruments"),
            ("quotes", "SELECT COUNT(*) FROM quotes"),
            ("bars_daily", "SELECT COUNT(*) FROM bars_daily"),
            ("last collection", "SELECT started_at||'  ok='||n_ok||' err='||n_err"
                                "||'  '||elapsed_s||'s' FROM collect_log "
                                "ORDER BY id DESC LIMIT 1"),
            ("latest trade date", "SELECT MAX(d_even) FROM quotes"),
        ]:
            try:
                v = con.execute(sql).fetchone()[0]
            except Exception:                                     # noqa: BLE001
                v = "-"
            print(f"  {label:20s} {v}")


def main() -> None:
    ap = argparse.ArgumentParser(description="TSE paper-trading data collector")
    ap.add_argument("--once", action="store_true", help="one snapshot then exit")
    ap.add_argument("--backfill", type=int, metavar="N",
                    help="fetch N daily bars per symbol then exit")
    ap.add_argument("--status", action="store_true", help="print table counts")
    args = ap.parse_args()

    from live.logging_setup import configure as _logcfg
    _logcfg()
    db.init()

    if args.status:
        status()
        return
    if args.backfill:
        backfill(args.backfill)
        status()
        return
    if args.once:
        collect_once()
        status()
        return

    print(f"collector running every {POLL_SECONDS}s over {len(UNIVERSE)} symbols")
    print("ctrl-c to stop\n")
    while True:
        stamp = datetime.now().strftime("%H:%M:%S")
        log.info(f"[{stamp}] collecting")
        try:
            collect_once()
        except Exception as e:                                    # noqa: BLE001
            log.warning(f"  cycle failed: {type(e).__name__}: {e}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
