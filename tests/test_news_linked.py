"""Symbol-linked headlines must also be visible in the global news feed."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live import db, news_impact as NI
from live import api_news_impact as API


def _app(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES ('irna','a','خبر الف','2026-12-20T10:00:00')")
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES ('irna','b','خبر ب','2026-12-20T09:00:00')")
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES ('irna','c','خبر ضعیف','2026-12-20T08:00:00')")
    con.execute("INSERT INTO events (channel,message_id,event_type,text,posted_at) "
                "VALUES ('irna','a','news','خبر الف','2026-12-20T10:00:00')")
    con.execute("INSERT INTO news_symbols (channel,message_id,symbol,source,confidence) "
                "VALUES ('irna','b','فولاد','model',0.8)")
    con.execute("INSERT INTO news_symbols (channel,message_id,symbol,source,confidence) "
                "VALUES ('irna','c','فولاد','lexicon',0.2)")
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES "
        "('irna','b','فولاد','model','positive',0.5,0.7,'دلیل','تحلیل اثر','test')")
    con.commit()
    con.close()
    real_connect = db.connect
    monkeypatch.setattr(API.db, "connect", lambda *a, **k: real_connect(path))
    app = FastAPI()
    app.include_router(API.router)
    return TestClient(app)


def test_linked_headlines_include_symbol_only_items(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch)
    d = client.get("/api/news/linked?limit=10&min_confidence=0.4").json()
    assert d["ok"] is True
    ids = {x["message_id"] for x in d["items"]}
    assert ids == {"b"}  # 'a' already comes from the events feed
    b = next(x for x in d["items"] if x["message_id"] == "b")
    assert b["symbol"] == "فولاد" and b["linked"] is True
    assert b["impact_reason"] == "دلیل"


def test_linked_headlines_respect_low_confidence(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch)
    d = client.get("/api/news/linked?limit=10&min_confidence=0.9").json()
    assert all(x["message_id"] != "c" for x in d["items"])
