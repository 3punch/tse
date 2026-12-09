"""News extraction must not hold a write transaction during model calls."""

from __future__ import annotations

import sqlite3

from live import db, events


def test_events_extracts_before_writing(tmp_path, monkeypatch):
    p = tmp_path / "paper.db"
    real_connect, real_session = db.connect, db.session
    db.init(p)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(p))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(p))

    with real_connect(p) as con:
        for i in range(2):
            con.execute(
                "INSERT INTO news_raw (channel,message_id,posted_at,text) "
                "VALUES ('c',?,'2026-01-01',?)",
                (f"m{i}", f"نماد فولاد در بورس متوقف شد شماره {i}"))

    def fake_extract(text, backend):
        con = sqlite3.connect(p, timeout=2)
        con.execute(
            "INSERT INTO collect_log (started_at,elapsed_s,n_ok,n_err) "
            "VALUES (datetime('now','localtime'),0,1,0)")
        con.commit()
        con.close()
        return []

    monkeypatch.setattr(events, "extract", fake_extract)
    assert events.run("lexicon", limit=2) == 0
    with real_connect(p) as con:
        assert con.execute("SELECT COUNT(*) n FROM collect_log").fetchone()["n"] >= 2
        assert con.execute("SELECT COUNT(*) n FROM news_seen").fetchone()["n"] == 2


def test_capacity_news_is_not_capital_increase():
    bad = [{"event_type": "capital_increase", "symbol": "فولاد",
            "symbols": ["فولاد"], "confidence": 0.9}]
    out = events._guard_event_types("افزایش ظرفیت پالایش نفت اصفهان", bad)
    assert out[0]["event_type"] == "other"
    assert out[0]["symbol"] is None

    good = [{"event_type": "capital_increase", "symbol": "فولاد"}]
    out = events._guard_event_types("افزایش سرمایه فولاد", good)
    assert out[0]["event_type"] == "capital_increase"


def test_state_endpoint_corrects_old_false_labels():
    from live import api
    events_dto = [{"event_type": "capital_increase", "symbol": None,
                   "text": "افزایش ظرفیت پالایش نفت اصفهان", "confidence": 0.8}]
    api._enrich_events(events_dto)
    assert events_dto[0]["event_type"] == "other"
    assert events_dto[0]["confidence"] == 0.0
