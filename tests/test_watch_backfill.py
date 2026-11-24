"""Watch-universe daily backfill must not touch the frozen research panel."""

from __future__ import annotations

import pandas as pd

from live import db, history
from live.config import INS_CODES, NEW_SYMBOLS, RESEARCH_UNIVERSE


def test_backfill_watch_seeds_daily_bars_only_for_new_symbols(tmp_path):
    dbfile = tmp_path / "paper.db"
    watch = tmp_path / "final_5min"
    watch.mkdir()
    sym = NEW_SYMBOLS[0]
    rows = []
    for day, close in (("2026-11-20", 1000), ("2026-11-21", 1010)):
        for hh, price in (("09:00", close), ("09:05", close + 5)):
            rows.append({
                "DateTime": pd.Timestamp(f"{day} {hh}"),
                "Open": price, "High": price + 2, "Low": price - 2,
                "Close": price, "Volume": 100, "TradeCount": 2,
                "Symbol": sym,
            })
    pd.DataFrame(rows).to_parquet(watch / f"{sym}.parquet", index=False)

    out = history.backfill_watch(verbose=False, db_path=dbfile, watch_dir=watch)
    assert out["ok"] and out["symbols"] == [sym]

    with db.connect(dbfile) as con:
        codes = {r[0] for r in con.execute("SELECT ins_code FROM instruments")}
        assert INS_CODES[sym] in codes
        assert INS_CODES[RESEARCH_UNIVERSE[0]] not in codes
        bars = con.execute(
            "SELECT d_even, close FROM bars_daily WHERE ins_code = ?",
            (INS_CODES[sym],)).fetchall()
        assert len(bars) == 2
        assert all(r["close"] > 0 for r in bars)

    # Idempotent: a second call must not duplicate rows.
    history.backfill_watch(verbose=False, db_path=dbfile, watch_dir=watch)
    with db.connect(dbfile) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM bars_daily WHERE ins_code = ?",
            (INS_CODES[sym],)).fetchone()[0] == 2
