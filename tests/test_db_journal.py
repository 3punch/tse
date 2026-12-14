"""SQLite journal-mode regression for Docker Desktop bind mounts."""

from __future__ import annotations

import sqlite3

from live import db


def test_schema_uses_rollback_journal_not_wal():
    assert "PRAGMA journal_mode = WAL" not in db.SCHEMA
    assert "PRAGMA foreign_keys" not in db.SCHEMA


def test_init_switches_legacy_wal_db_to_delete(tmp_path):
    p = tmp_path / "paper.db"
    con = sqlite3.connect(p)
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript("CREATE TABLE legacy (id INTEGER PRIMARY KEY);")
    con.close()

    db.init(p)

    con = db.connect(p)
    busy = con.execute("PRAGMA busy_timeout").fetchone()[0]
    fk = con.execute("PRAGMA foreign_keys").fetchone()[0]
    assert busy == 30000 and fk == 1
    mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    con.close()
    assert mode == "delete"
    assert "legacy" in tables
    assert "instruments" in tables


def test_init_runs_full_schema_once_per_path(tmp_path, monkeypatch):
    p = tmp_path / "paper.db"
    real_connect = db.connect
    calls = {"scripts": 0}

    class Counted:
        def __init__(self, con):
            self._con = con

        def __enter__(self):
            self._con.__enter__()
            return self

        def __exit__(self, *args):
            return self._con.__exit__(*args)

        def execute(self, *args, **kwargs):
            return self._con.execute(*args, **kwargs)

        def executescript(self, *args, **kwargs):
            calls["scripts"] += 1
            return self._con.executescript(*args, **kwargs)

    monkeypatch.setattr(db, "connect", lambda *a, **k: Counted(real_connect(*a, **k)))
    db.init(p)
    db.init(p)
    assert calls["scripts"] == 1
