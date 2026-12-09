"""Regression test for the placeholder-quote tradability defect.

A quote with a positive price but zero volume, zero trades and zero OHLC was
reported as ALLOWED, advertising a tradable symbol with no executable market.
"""

from __future__ import annotations

import sqlite3

from live import broker, db

CODE = "3852095410555234"
SESSION = 20261205


def _db(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))
    return path


def _insert_quote(con, *, volume=0.0, trades=0.0, state="مجاز"):
    con.execute(
        "INSERT INTO instruments (ins_code,symbol) VALUES (?,?)", (CODE, "وزمین"))
    con.execute(
        "INSERT INTO quotes (ins_code,d_even,h_even,open,high,low,close,last,ref,"
        "volume,trade_count,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (CODE, SESSION, 61106, 0.0, 0.0, 0.0, 2125.0, 2125.0, 2125.0,
         volume, trades, state))


def test_placeholder_quote_is_not_tradable(tmp_path, monkeypatch):
    path = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(path)
    _insert_quote(con)
    con.commit()
    state, why = broker.tradability(con, "وزمین", expected_session=SESSION)
    con.close()
    assert state == broker.TRADABILITY_UNKNOWN
    assert "no trading activity" in why


def test_real_traded_quote_stays_allowed(tmp_path, monkeypatch):
    path = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(path)
    _insert_quote(con, volume=1500.0, trades=42.0)
    con.execute("UPDATE quotes SET open=2100,high=2140,low=2090")
    con.commit()
    state, why = broker.tradability(con, "وزمین", expected_session=SESSION)
    con.close()
    assert state == broker.TRADABILITY_ALLOWED, why


def test_halted_state_still_wins(tmp_path, monkeypatch):
    path = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(path)
    _insert_quote(con, state="ممنوع-متوقف")
    con.commit()
    state, _ = broker.tradability(con, "وزمین", expected_session=SESSION)
    con.close()
    assert state == broker.TRADABILITY_HALTED


