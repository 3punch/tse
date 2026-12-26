"""Forward paper-trade study: protocol seal, honest accounting, no real orders."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from live import api, db, forward
from live.config import INS_CODES


@pytest.fixture
def fdb(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_connect = db.connect
    db.init(path)
    con = real_connect(path)
    con.execute("INSERT INTO instruments (ins_code, symbol) VALUES (?,?)",
                (INS_CODES["فولاد"], "فولاد"))
    con.execute("INSERT INTO instruments (ins_code, symbol) VALUES (?,?)",
                (INS_CODES["عیار"], "عیار"))
    con.commit()
    con.close()
    monkeypatch.setattr(forward, "_connect_for_tests", lambda: real_connect(path), raising=False)
    return path, real_connect


def _rows(con, d_even, ins, opens, closes, highs, lows):
    for s, o, c, h, l in zip(d_even, opens, closes, highs, lows):
        con.execute(
            "INSERT OR REPLACE INTO bars_daily (ins_code,d_even,open,high,low,close) "
            "VALUES (?,?,?,?,?,?)", (ins, s, o, h, l, c))
    con.commit()


def test_protocol_seal_is_valid_and_detects_edits(tmp_path, monkeypatch):
    seal = forward.protocol_check()
    assert seal["ok"] and seal["sha256"] == seal["expected"]
    fake = tmp_path / "doc.md"
    fake.write_text("دستکاریشده", encoding="utf-8")
    monkeypatch.setattr(forward, "_DOC", fake)
    assert forward.protocol_check()["ok"] is False


def test_decide_respects_window_and_records_no_trade(fdb, monkeypatch):
    path, connect = fdb
    monkeypatch.setattr(
        forward.advisor, "build_report",
        lambda con, params: {"candidates": [], "actual_scorer": "h3", "rule_hash": "r"})
    con = connect(path)
    day = datetime(2026, 12, 7, 16, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    out = forward.decide(con, now=day)
    assert out["ok"] and out["recorded"] is False
    assert out["reason"] == "outside decision window"

    night = datetime(2026, 12, 7, 22, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    con.execute("INSERT INTO quotes (ins_code,d_even,h_even,last) VALUES (?,?,?,?)",
                (INS_CODES["فولاد"], 20261207, 1, 1000.0))
    con.commit()
    out = forward.decide(con, now=night)
    assert out["ok"] and out["recorded"] and out["action"] == "NO_TRADE"
    rows = con.execute("SELECT * FROM forward_journal").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "no_trade"
    con.close()


def test_resolve_uses_next_open_costs_and_gold(fdb):
    path, connect = fdb
    con = connect(path)
    sessions = [20261202, 20261203, 20261204, 20261205]
    _rows(con, sessions, INS_CODES["فولاد"],
          [100, 101, 102, 103], [101, 102, 103, 120],
          [102, 103, 104, 121], [100, 101, 102, 119])
    _rows(con, sessions, INS_CODES["عیار"],
          [1000, 1001, 1002, 1003], [1001, 1002, 1003, 1100],
          [1002, 1003, 1004, 1101], [1000, 1001, 1002, 1099])
    con.execute(
        "INSERT INTO forward_journal (protocol,signal_session,action,symbol,score,status) "
        "VALUES (?,?,?,?,?,?)", (forward.PROTOCOL, 20261201, "BUY", "فولاد", 0.95, "pending"))
    con.commit()

    out = forward.resolve(con)
    assert out["ok"] and out["resolved"] == 1
    row = con.execute("SELECT * FROM forward_journal").fetchone()
    assert row["status"] == "resolved"
    assert row["entry_session"] == 20261202 and row["entry_open"] == 100
    assert row["exit_session"] == 20261205 and row["exit_close"] == 120
    assert row["gold_entry"] == 1000 and row["gold_exit"] == 1100
    assert row["gross"] == pytest.approx(0.20, abs=1e-6)
    assert row["cost_main"] > forward.COST_MAIN
    assert row["net_main"] == pytest.approx(row["gross"] - row["cost_main"], abs=1e-9)
    assert row["excess_main"] == pytest.approx(row["net_main"] - 0.10, abs=1e-9)
    assert row["book_excess_main"] == pytest.approx(0.30 * row["excess_main"], abs=1e-9)
    con.close()


def test_kill_a_after_thirty_losing_trades(fdb):
    path, connect = fdb
    con = connect(path)
    for i in range(30):
        con.execute(
            "INSERT INTO forward_journal (protocol,signal_session,action,symbol,score,"
            "status,net_main,book_excess_main,gross,excess_main) "
            "VALUES (?,?,?,?,?,'resolved',?,?,?,?)",
            (forward.PROTOCOL, 20260101 + i, "BUY", "فولاد", 0.9 + i * 0.001,
             -0.01, -0.01, -0.01, -0.01))
    con.commit()
    s = forward.status(con)
    assert s["resolved_trades"] == 30
    assert s["kill_a"] is True
    assert s["verdict"] == "not_conclusive"
    assert s["estimated_years_to_verdict"] > 0
    con.close()


def test_tick_never_touches_protected_book(fdb, monkeypatch):
    path, connect = fdb
    monkeypatch.setattr(
        forward.advisor, "build_report",
        lambda con, params: {"candidates": [], "actual_scorer": "h3", "rule_hash": "r"})
    con = connect(path)
    con.execute("INSERT INTO quotes (ins_code,d_even,h_even,last) VALUES (?,?,?,?)",
                (INS_CODES["فولاد"], 20261207, 1, 1000.0))
    con.commit()
    before = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("orders", "fills", "positions")]
    # Pass an explicit night timestamp inside the 20:00-01:00 decision window so
    # the test exercises a real tick without depending on wall-clock Tehran time.
    night = datetime(2026, 12, 7, 22, 0, tzinfo=ZoneInfo("Asia/Tehran"))
    out = forward.tick(con, now=night)
    assert out["ok"] is True and out["decision"]["recorded"] is True
    after = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
             for t in ("orders", "fills", "positions")]
    assert before == after == [0, 0, 0]
    con.close()


def test_api_endpoints_are_readable(monkeypatch, fdb):
    path, connect = fdb
    monkeypatch.setattr(api.db, "connect", lambda: connect(path))
    client = TestClient(api.app)
    status = client.get("/api/forward/status")
    assert status.status_code == 200 and status.json()["protocol"] == "forward_v1"
    journal = client.get("/api/forward/journal")
    assert journal.status_code == 200 and isinstance(journal.json(), list)
    report = client.get("/api/forward/report")
    assert report.status_code == 200 and "آزمون آیندهنگر" in report.text
