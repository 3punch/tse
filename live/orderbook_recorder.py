"""Lightweight order-book & real-flow snapshot recorder for Bookmap & Radar.

Records periodic 5-level order books and real/legal buyer-seller counts into
SQLite (`orderbook_snapshots`) whenever live books are polled, so intraday
depth history and wall-removal patterns accumulate over time without hammering
TSETMC.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import Any

DEFAULT_RETENTION_DAYS = max(1, int(os.environ.get("TSE_OB_RETENTION_DAYS", "30")))
_LAST_PRUNE_AT = 0.0
_PRUNE_INTERVAL_S = 3600.0

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS orderbook_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol         TEXT NOT NULL,
    session_date   TEXT NOT NULL,
    collected_at   TEXT NOT NULL,
    last_price     REAL,
    queue_state    TEXT,
    queue_volume   REAL,
    bids_json      TEXT NOT NULL,
    asks_json      TEXT NOT NULL,
    real_buy_vol   REAL,
    real_sell_vol  REAL,
    real_buy_cnt   INTEGER,
    real_sell_cnt  INTEGER,
    UNIQUE(symbol, collected_at)
);
CREATE INDEX IF NOT EXISTS ix_ob_sym_date
    ON orderbook_snapshots(symbol, session_date, collected_at);
"""


def init(con: sqlite3.Connection) -> None:
    con.executescript(TABLE_SQL)


def prune_old_snapshots(
    con: sqlite3.Connection,
    *,
    keep_days: int = DEFAULT_RETENTION_DAYS,
    now: datetime | None = None,
) -> int:
    """Delete orderbook snapshots older than `keep_days` (default 30 days)."""
    init(con)
    days = max(1, int(keep_days))
    ref = now or datetime.now(UTC).astimezone()
    cutoff = (ref - timedelta(days=days)).strftime("%Y-%m-%d")
    cur = con.execute("DELETE FROM orderbook_snapshots WHERE session_date < ?", (cutoff,))
    con.commit()
    return int(cur.rowcount or 0)


def record_snapshot(
    con: sqlite3.Connection,
    symbol: str,
    book: dict[str, Any] | None,
    *,
    flow: dict[str, Any] | None = None,
    last_price: float | None = None,
    collected_at: str | None = None,
) -> bool:
    """Persist one 5-level book snapshot. Safe on partial or empty books."""
    if not symbol or not isinstance(book, dict) or not book.get("available"):
        return False
    init(con)
    ts = collected_at or datetime.now(UTC).astimezone().isoformat(timespec="seconds")
    session_date = str(ts)[:10]
    bids = book.get("bids") or []
    asks = book.get("asks") or []
    if not bids and not asks:
        return False
    flow_row = flow or {}
    con.execute(
        """
        INSERT OR IGNORE INTO orderbook_snapshots(
            symbol, session_date, collected_at, last_price, queue_state, queue_volume,
            bids_json, asks_json, real_buy_vol, real_sell_vol, real_buy_cnt, real_sell_cnt
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            str(symbol),
            session_date,
            str(ts),
            float(last_price) if last_price is not None else None,
            book.get("queue"),
            float(book.get("queue_volume") or 0),
            json.dumps(bids[:5], ensure_ascii=False),
            json.dumps(asks[:5], ensure_ascii=False),
            float(flow_row.get("real_buy_vol")) if flow_row.get("real_buy_vol") is not None else None,
            float(flow_row.get("real_sell_vol")) if flow_row.get("real_sell_vol") is not None else None,
            int(flow_row.get("real_buy_cnt")) if flow_row.get("real_buy_cnt") is not None else None,
            int(flow_row.get("real_sell_cnt")) if flow_row.get("real_sell_cnt") is not None else None,
        ),
    )
    con.commit()
    global _LAST_PRUNE_AT
    now_m = time.monotonic()
    if now_m - _LAST_PRUNE_AT >= _PRUNE_INTERVAL_S:
        _LAST_PRUNE_AT = now_m
        prune_old_snapshots(con)
    return True


def snapshots_for(
    con: sqlite3.Connection,
    symbol: str,
    *,
    session_date: str | None = None,
    limit: int = 240,
) -> list[dict[str, Any]]:
    init(con)
    lim = max(1, min(1000, int(limit)))
    if session_date:
        rows = con.execute(
            "SELECT * FROM orderbook_snapshots WHERE symbol = ? AND session_date = ?"
            " ORDER BY collected_at ASC LIMIT ?",
            (str(symbol), str(session_date), lim),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT * FROM ("
            "  SELECT * FROM orderbook_snapshots WHERE symbol = ?"
            "  ORDER BY collected_at DESC LIMIT ?"
            ") ORDER BY collected_at ASC",
            (str(symbol), lim),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            item["bids"] = json.loads(item.pop("bids_json", "[]") or "[]")
        except ValueError:
            item["bids"] = []
        try:
            item["asks"] = json.loads(item.pop("asks_json", "[]") or "[]")
        except ValueError:
            item["asks"] = []
        out.append(item)
    return out
