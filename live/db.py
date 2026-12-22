"""SQLite schema for the paper-trading platform.

Design rules, each one a lesson from the research phase:

1. Every table is append-only except `instruments`. Nothing is updated in place,
   so a decision can always be replayed from the log.
2. `quotes` is keyed by (ins_code, d_even, h_even) — the exchange's own trade
   date and time. Re-polling the same snapshot is idempotent instead of
   duplicating rows.
3. `decisions` stores the full calculation chain, not just the outcome. The UI
   must be able to show *why* a trade happened, and a rejected decision is as
   important as an executed one.
4. `rule_hash` is written into every decision. If the live rule ever drifts from
   the pre-registered one, the hash makes it visible after the fact rather than
   silently.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from live.config import DB_PATH

SCHEMA = """
-- Journal mode and foreign keys are set per connection by connect()/init().
-- Keeping PRAGMA here made every db.init() request an exclusive lock on a
-- bind-mounted database, which blocked the read endpoints under Docker.
CREATE TABLE IF NOT EXISTS instruments (
    ins_code     TEXT PRIMARY KEY,
    symbol       TEXT NOT NULL,
    name         TEXT,
    first_seen   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_seen    TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_instruments_symbol ON instruments(symbol);

CREATE TABLE IF NOT EXISTS quotes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ins_code     TEXT NOT NULL,
    collected_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    d_even       INTEGER NOT NULL,
    h_even       INTEGER NOT NULL,
    open         REAL, high REAL, low REAL,
    close        REAL, last REAL, ref REAL,
    volume       REAL, value REAL, trade_count REAL,
    state        TEXT,
    UNIQUE (ins_code, d_even, h_even)
);
CREATE INDEX IF NOT EXISTS ix_quotes_d ON quotes(d_even, h_even);

CREATE TABLE IF NOT EXISTS bars_daily (
    ins_code     TEXT NOT NULL,
    d_even       INTEGER NOT NULL,
    open         REAL, high REAL, low REAL,
    close        REAL, ref REAL,
    last_price   REAL,
    volume       REAL, value REAL, trade_count REAL,
    PRIMARY KEY (ins_code, d_even)
);

CREATE TABLE IF NOT EXISTS collect_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    elapsed_s    REAL,
    n_ok         INTEGER,
    n_err        INTEGER,
    note         TEXT
);

-- Every evaluation, executed or rejected. This is the audit trail.
CREATE TABLE IF NOT EXISTS decisions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    decided_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    session_date  TEXT NOT NULL,
    symbol        TEXT,
    score_raw     REAL,
    score_cal     REAL,
    threshold     REAL,
    expected_excess REAL,
    cost          REAL,
    gate_passed   INTEGER,
    sleeve        REAL,
    action        TEXT,          -- BUY | SELL | HOLD | REJECT
    reason        TEXT,
    rule_hash     TEXT,
    llm_event     TEXT,          -- JSON, null when the event layer is in shadow
    llm_veto      INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_decisions_date ON decisions(session_date);

-- Single-row cash account for the paper book.
CREATE TABLE IF NOT EXISTS account (
    id          INTEGER PRIMARY KEY,
    cash        REAL NOT NULL,
    start_cash  REAL NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id  INTEGER REFERENCES decisions(id),
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    symbol       TEXT NOT NULL,
    side         TEXT NOT NULL,  -- BUY | SELL
    qty          INTEGER NOT NULL,
    ref_price    REAL,
    status       TEXT NOT NULL,  -- FILLED | NO_FILL_LIMIT_UP | NO_FILL_NO_DATA
    note         TEXT
);

CREATE TABLE IF NOT EXISTS fills (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER REFERENCES orders(id),
    filled_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    symbol       TEXT NOT NULL,
    side         TEXT NOT NULL,
    qty          INTEGER NOT NULL,
    price        REAL NOT NULL,
    slippage     REAL,
    cost         REAL
);

CREATE TABLE IF NOT EXISTS positions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol       TEXT NOT NULL,
    opened_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    entry_price  REAL NOT NULL,
    qty          INTEGER NOT NULL,
    entry_cost   REAL,
    exit_price   REAL,
    closed_at    TEXT,
    exit_cost    REAL,
    pnl          REAL,
    exit_reason  TEXT
);
CREATE INDEX IF NOT EXISTS ix_positions_open ON positions(closed_at);

-- LLM event extraction. Shadow mode first: written here, not acted on.
CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    extracted_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    source       TEXT,
    channel      TEXT,
    message_id   TEXT,
    posted_at    TEXT,
    text         TEXT,
    event_type   TEXT,
    symbol       TEXT,
    direction    TEXT,
    magnitude    TEXT,
    confidence   REAL,
    model        TEXT,
    raw_json     TEXT
);

-- Official per-symbol events straight from the exchange supervisor:
-- halts, resumptions, capital changes, price adjustments. Structured, dated,
-- and authoritative — no NLP involved. This is the tradability gate.
CREATE TABLE IF NOT EXISTS symbol_events (
    event_id     TEXT PRIMARY KEY,
    ins_code     TEXT,
    symbol       TEXT,
    event_type   TEXT,
    gregorian    TEXT,
    jalali       TEXT,
    title        TEXT,
    description  TEXT,
    old_value    TEXT,
    new_value    TEXT,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_sysev_symbol ON symbol_events(symbol, gregorian);
CREATE INDEX IF NOT EXISTS ix_sysev_type ON symbol_events(event_type);

-- Which headlines the extractor has already judged, including the ones it
-- rejected. Without this, "irrelevant" is never persisted, so every cycle
-- re-labels the same rows: 227 items cost ~2.5 min of GPU per cycle forever.
CREATE TABLE IF NOT EXISTS forward_journal (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    protocol        TEXT NOT NULL,
    decided_at      TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    signal_session  INTEGER NOT NULL,
    action          TEXT NOT NULL,
    symbol          TEXT,
    score           REAL,
    actual_scorer   TEXT,
    rule_hash       TEXT,
    signal_close    REAL,
    entry_session   INTEGER,
    entry_open      REAL,
    exit_session    INTEGER,
    exit_close      REAL,
    gold_entry      REAL,
    gold_exit       REAL,
    gross           REAL,
    cost_main       REAL,
    cost_stress     REAL,
    net_main        REAL,
    net_stress      REAL,
    gold_return     REAL,
    excess_main     REAL,
    book_excess_main REAL,
    status          TEXT NOT NULL,
    note            TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_forward_once
    ON forward_journal(protocol, signal_session, COALESCE(symbol, ''));

CREATE TABLE IF NOT EXISTS corporate_actions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ins_code           TEXT NOT NULL,
    symbol             TEXT,
    d_even             INTEGER NOT NULL,
    kind               TEXT NOT NULL DEFAULT 'price_adjust',
    ratio              REAL,
    close_adjusted     REAL,
    close_unadjusted   REAL,
    corporate_type_code TEXT,
    raw_json           TEXT,
    fetched_at         TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (ins_code, d_even, kind)
);
CREATE INDEX IF NOT EXISTS ix_corp_actions_symbol ON corporate_actions(symbol, d_even);

CREATE TABLE IF NOT EXISTS news_seen (
    channel     TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    seen_at     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    relevant    INTEGER NOT NULL,
    n_events    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (channel, message_id)
);

CREATE TABLE IF NOT EXISTS news_raw (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    channel      TEXT NOT NULL,
    message_id   TEXT NOT NULL,
    posted_at    TEXT,
    text         TEXT,
    views        INTEGER,
    UNIQUE (channel, message_id)
);

-- Display-only news -> symbol links. Deliberately separate from events.symbol,
-- which stays strict because a wrong symbol there could move a position.
-- Every row records how the link was made so the UI can label weak matches.
CREATE TABLE IF NOT EXISTS news_symbols (
    channel     TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    source      TEXT NOT NULL,
    confidence  REAL NOT NULL,
    phrase      TEXT,
    impact      TEXT,
    PRIMARY KEY (channel, message_id, symbol)
);
CREATE INDEX IF NOT EXISTS ix_news_symbols_symbol ON news_symbols(symbol);

-- Deterministic Advisor Core reports. Append-only: a report hash identifies a
-- replayable candidate set/explanation; shadow proposals live separately.
CREATE TABLE IF NOT EXISTS advisor_reports (
    report_hash       TEXT PRIMARY KEY,
    explanation_hash  TEXT NOT NULL,
    created_at        TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at        TEXT,
    as_of             TEXT,
    universe_mode     TEXT NOT NULL,
    scorer            TEXT NOT NULL,
    rule_hash         TEXT NOT NULL,
    params_json       TEXT NOT NULL,
    report_json       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS advisor_shadow_proposals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    report_hash  TEXT NOT NULL,
    symbol       TEXT,
    action       TEXT,
    proposal_json TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_advisor_shadow_report
    ON advisor_shadow_proposals(report_hash);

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


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 30000")
    con.execute("PRAGMA foreign_keys = ON")
    return con


_INIT_LOCK = threading.Lock()
_INITIALISED: set[str] = set()


def init(path: Path | str = DB_PATH) -> None:
    """Create/migrate the schema once per process and database file.

    Running the full SCHEMA on every engine cycle was itself a write on a
    bind-mounted SQLite file. While a headline analysis held the writer,
    `db.init()` in the trading cycle failed with "database is locked".
    """
    # Always open the connection: the safety guard rejects the protected
    # production path here. Only the expensive DDL is skipped after the first
    # successful init for this file.
    with connect(path) as con:
        key = str(Path(path).resolve())
        with _INIT_LOCK:
            if key in _INITIALISED:
                return
            # Migrate legacy WAL databases once. Do not request a journal-mode
            # change on every call: on a Windows bind mount that needs an
            # exclusive lock and can block the whole web process.
            mode = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            if mode != "delete":
                con.execute("PRAGMA journal_mode = DELETE")
            con.executescript(SCHEMA)
            # Lightweight forward migration: add columns older files lack.
            have = {r[1] for r in con.execute("PRAGMA table_info(bars_daily)")}
            if "last_price" not in have:
                con.execute("ALTER TABLE bars_daily ADD COLUMN last_price REAL")
            ev_cols = {r[1] for r in con.execute("PRAGMA table_info(events)")}
            if "symbol_source" not in ev_cols:
                con.execute("ALTER TABLE events ADD COLUMN symbol_source TEXT")
            ns_cols = {r[1] for r in con.execute("PRAGMA table_info(news_symbols)")}
            if "impact" not in ns_cols:
                con.execute("ALTER TABLE news_symbols ADD COLUMN impact TEXT")
        _INITIALISED.add(key)


@contextmanager
def session(path: Path | str = DB_PATH):
    """Context manager that commits on success and rolls back on error."""
    con = connect(path)
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


if __name__ == "__main__":
    init()
    with connect() as c:
        tables = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    print(f"initialised {DB_PATH}")
    print("tables:", ", ".join(tables))
