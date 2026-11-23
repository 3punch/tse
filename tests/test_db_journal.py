"""SQLite journal-mode regression for Docker Desktop bind mounts."""

from __future__ import annotations

import sqlite3

from live import db


def test_schema_uses_rollback_journal_not_wal():
    assert "PRAGMA journal_mode = DELETE" in db.SCHEMA
    assert "PRAGMA journal_mode = WAL" not in db.SCHEMA


def test_init_switches_legacy_wal_db_to_delete(tmp_path):
    p = tmp_path / "paper.db"
    con = sqlite3.connect(p)
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript("CREATE TABLE legacy (id INTEGER PRIMARY KEY);")
    con.close()

    db.init(p)

    con = sqlite3.connect(p)
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    con.close()
    assert mode == "delete"
    assert "legacy" in tables
    assert "instruments" in tables
