"""Hermetic engine test for the LLM decision path."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from live import db, engine, strategies
from live.config import UNIVERSE
from live.sources import tsetmc

SYMBOL = "فولاد"


FRESH_AT = datetime(2026, 1, 7, 12, 0, tzinfo=ZoneInfo("Asia/Tehran"))


@pytest.fixture
def llm_db(tmp_path, monkeypatch):
    p = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(p)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(p))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(p))
    # `cycle()` runs a news tick after the trading block; keep this test
    # hermetic and focused on the LLM path.
    monkeypatch.setattr(engine, "news_tick",
                        lambda force=False: {"fetched": 0, "events": 0,
                                             "skipped": True})
    monkeypatch.setattr(strategies, "SETTINGS_PATH", tmp_path / "settings.json")
    strategies.save_settings({
        "decision_mode": "llm", "scorer": "momentum",
        "trading_enabled": False, "rebalance_sessions": 1,
        "sleeve": 0.25, "quantile": 0.90,
    })
    dates = ["20260101", "20260102", "20260103", "20260104",
             "20260105", "20260106", "20260107"]
    # The LLM only ever sees the top MAX_CANDIDATES (5) names, and
    # `parse_proposal` rejects any symbol outside that allowlist. A flat
    # universe ties every momentum score at 0.5, so the candidate list would
    # degrade to `UNIVERSE` order and فولاد (index 9) would never be offered.
    # Giving فولاد a rising series keeps it rank 1 without changing the shape
    # of the rest of the panel.
    path = {"20260101": 90.0, "20260102": 92.0, "20260103": 94.0,
            "20260104": 96.0, "20260105": 98.0, "20260106": 100.0,
            "20260107": 100.0}
    with real_connect(p) as con:
        for i, sym in enumerate(UNIVERSE):
            ins = f"CODE{i}-{sym}"
            con.execute(
                "INSERT OR REPLACE INTO instruments"
                " (ins_code,symbol,name,last_seen) VALUES (?,?,?,?)",
                (ins, sym, sym, "2026-01-01"))
            for d in dates:
                px = path[d] if sym == SYMBOL else 90.0
                con.execute(
                    "INSERT OR IGNORE INTO quotes"
                    " (ins_code,d_even,h_even,open,high,low,close,last,ref,"
                    " volume,value,trade_count,state) VALUES"
                    " (?,?,120000,?,?,?,?,?,?,10,1000,1,'مجاز')",
                    (ins, d, px, px + 1, px - 1, px, px, px))
                con.execute(
                    "INSERT OR IGNORE INTO bars_daily"
                    " (ins_code,d_even,open,high,low,close,ref,last_price,"
                    " volume,value,trade_count) VALUES"
                    " (?,?,?,?,?,?,?,?,10,1000,1)",
                    (ins, d, px, px + 1, px - 1, px, px, px))
    monkeypatch.setattr(tsetmc, "snapshot", lambda symbols, **kw: [
        {"ins_code": f"CODE{i}-{sym}", "symbol": sym, "name": sym,
         "d_even": 20260107, "h_even": 120000,
         "open": 100.0 if sym == SYMBOL else 90.0,
         "high": 101.0 if sym == SYMBOL else 91.0,
         "low": 99.0 if sym == SYMBOL else 89.0,
         "close": 100.0 if sym == SYMBOL else 90.0,
         "last": 100.0 if sym == SYMBOL else 90.0,
         "ref": 100.0 if sym == SYMBOL else 90.0,
         "volume": 10, "value": 1000, "trade_count": 1, "state": "مجاز"}
        for i, sym in enumerate(UNIVERSE)
    ])
    return p


def test_engine_records_llm_proposal_and_paper_veto(llm_db):
    def fake_client(_):
        return json.dumps({"action": "BUY", "symbol": "فولاد",
                           "reason": "safe test reason", "confidence": 0.7},
                          ensure_ascii=False)

    result = engine.cycle(verbose=False, llm_client=fake_client, at=FRESH_AT)
    assert result["llm"]["status"] in {"responded", "accepted", "vetoed"}
    assert result["llm"]["vetoed"] is True
    assert result["llm"]["final_action"] == "OBSERVE"
    with db.connect() as con:
        rows = con.execute(
            "SELECT action, llm_event, llm_veto FROM decisions "
            "ORDER BY id DESC LIMIT 1").fetchall()
    assert rows and rows[0]["action"] == "OBSERVE"
    assert rows[0]["llm_veto"] == 1
    audit = json.loads(rows[0]["llm_event"])
    assert audit["status"] == "vetoed"
    assert audit["proposal"]["action"] == "BUY"
    assert any(c["name"] == "paper_only" for c in audit["checks"])
    with db.connect() as con:
        assert con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"] == 0


def test_llm_client_can_write_while_cycle_is_running(llm_db):
    """The LLM call must not sit inside an open write transaction."""
    p = llm_db
    with db.connect() as con:
        con.execute(
            "INSERT INTO positions (symbol,opened_at,entry_price,qty,entry_cost) "
            "VALUES (?,'2026-01-01 12:00:00',100,1,100)", (SYMBOL,))

    def fake_client(_):
        con = sqlite3.connect(p, timeout=2)
        con.execute(
            "INSERT INTO collect_log (started_at,elapsed_s,n_ok,n_err) "
            "VALUES (datetime('now','localtime'),0,1,0)")
        con.commit()
        con.close()
        return json.dumps({"action": "HOLD", "symbol": None,
                           "reason": "test hold", "confidence": 0.5},
                          ensure_ascii=False)

    result = engine.cycle(verbose=False, llm_client=fake_client, at=FRESH_AT)
    assert result["llm"]["final_action"] == "HOLD"
    with db.connect() as con:
        assert con.execute("SELECT COUNT(*) n FROM collect_log").fetchone()["n"] >= 2


def test_engine_falls_back_when_llm_client_fails(llm_db):
    def boom(_):
        raise RuntimeError("down")

    result = engine.cycle(verbose=False, llm_client=boom, at=FRESH_AT)
    assert result["llm"]["status"] == "unavailable"
    with db.connect() as con:
        row = con.execute(
            "SELECT llm_event, llm_veto FROM decisions "
            "ORDER BY id DESC LIMIT 1").fetchone()
    audit = json.loads(row["llm_event"])
    assert audit["decision_rule"] == "heuristic_fallback"
    assert row["llm_veto"] == 0
