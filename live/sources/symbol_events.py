"""Official per-symbol events: halts, resumptions, capital changes.

Why this exists next to the LLM news layer: it solves a different problem, better.

  news + LLM      answers "what is the macro regime" — 210 headlines yield 62
                  events, of which only ONE names a universe ticker, because
                  general RSS feeds carry macro news rather than stock news.
  this module     answers "can I trade this symbol today" — structured,
                  dated, authoritative, and it needs no model at all.

Measured on فولاد: 100 rows covering 2025-09-16 to 2026-08-31, of which 98 are
`supervisor_message` — including "توقف نماد" and "بازگشایی نماد". Those are the
exact events that decide whether an order can fill, and the research already
found that 13.3% of bars sit at a price limit and 80-day halt gaps produced
phantom entries. A halt you learn about from a keyword match is too late.

Backend: algotik_tse.core.symbol_events.get_symbol_events, which goes through
old.tsetmc.com and is slow (~20 s per symbol). Run it on a schedule, not in the
5-minute path.

    python -m live.sources.symbol_events --fetch
    python -m live.sources.symbol_events --fetch --symbols فولاد خودرو
    python -m live.sources.symbol_events --status
"""

from __future__ import annotations

import argparse
import time

from live import db
from live.config import UNIVERSE
import logging

log = logging.getLogger(__name__)


def _s(v, limit: int = 400) -> str:
    """Cell -> str. pandas NA is not falsy: `NA or ""` raises, so check first."""
    try:
        if v is None or (isinstance(v, float) and v != v):
            return ""
        if str(v) in ("<NA>", "nan", "NaT", "None"):
            return ""
    except Exception:                                             # noqa: BLE001
        return ""
    return str(v)[:limit]


def _ins_codes() -> dict[str, str]:
    with db.connect() as con:
        return {r["symbol"]: r["ins_code"]
                for r in con.execute("SELECT symbol, ins_code FROM instruments")}


def fetch(symbols: list[str] | None = None, limit: int = 100,
          verbose: bool = True) -> int:
    """Pull official events for each symbol. Idempotent on EventID."""
    from algotik_tse.core.symbol_events import get_symbol_events

    db.init()
    symbols = symbols or UNIVERSE
    codes = _ins_codes()
    total = 0
    for sym in symbols:
        t0 = time.time()
        try:
            df = get_symbol_events(sym, limit=limit, progress=False)
        except Exception as e:                                    # noqa: BLE001
            if verbose:
                log.warning(f"  {sym:10s} FAIL {type(e).__name__}: {str(e)[:50]}")
            continue
        if df is None or len(df) == 0:
            if verbose:
                log.info(f"  {sym:10s} 0 events")
            continue
        rows = []
        for _, r in df.iterrows():
            eid = _s(r.get("EventID"), 64)
            if not eid:
                continue
            rows.append((
                eid, _s(r.get("InsCode"), 32) or codes.get(sym, ""),
                sym, _s(r.get("EventType"), 64),
                _s(r.get("GregorianDate"), 32), _s(r.get("JalaliDate"), 32),
                _s(r.get("Title"), 400), _s(r.get("Description"), 800),
                _s(r.get("OldValue"), 200), _s(r.get("NewValue"), 200),
            ))
        with db.session() as con:
            before = con.total_changes
            con.executemany(
                "INSERT OR IGNORE INTO symbol_events (event_id,ins_code,symbol,"
                "event_type,gregorian,jalali,title,description,old_value,new_value) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            new = con.total_changes - before
        total += new
        if verbose:
            log.info(f"  {sym:10s} {len(df):3d} events, {new:3d} new  "
                  f"({time.time() - t0:.0f}s)")
    return total


def status() -> None:
    with db.connect() as con:
        n = con.execute("SELECT COUNT(*) FROM symbol_events").fetchone()[0]
        log.info(f"  symbol_events rows : {n}")
        for r in con.execute("SELECT event_type, COUNT(*) c FROM symbol_events "
                             "GROUP BY event_type ORDER BY c DESC"):
            log.info(f"    {r['event_type']:20s} {r['c']}")
        # The only two categories that block execution.
        log.info("\n  tradability-relevant (last 10):")
        for r in con.execute(
                "SELECT symbol, gregorian, substr(title,1,62) t FROM symbol_events "
                "WHERE title LIKE '%توقف%' OR title LIKE '%بازگشایی%' "
                "ORDER BY gregorian DESC LIMIT 10"):
            log.info(f"    {r['gregorian']}  {r['symbol']:8s} {r['t']}")


def main() -> None:
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser(description="official per-symbol events")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--symbols", nargs="*")
    ap.add_argument("--limit", type=int, default=100)
    args = ap.parse_args()
    if args.status:
        status()
        return
    if args.fetch:
        n = fetch(args.symbols, args.limit)
        print(f"\n{n} new rows in symbol_events")
        status()
        return
    ap.print_help()


if __name__ == "__main__":
    main()
