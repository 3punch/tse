"""Automatic impact analysis is opt-in and single-headline analysis is exact."""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live import db, news_impact as NI, news_impact_auto as AUTO
from live.api_news_impact import router


def test_auto_analysis_is_on_by_default_and_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(AUTO, "STATE_PATH", tmp_path / "auto.json")
    assert AUTO.load()["enabled"] is True
    AUTO.set_enabled(False)
    assert AUTO.load()["enabled"] is False
    AUTO.set_enabled(True)
    assert AUTO.load()["enabled"] is True
    assert AUTO.status()["enabled"] is True


def test_tick_does_nothing_while_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(AUTO, "STATE_PATH", tmp_path / "auto.json")
    AUTO.set_enabled(False)
    called = []
    monkeypatch.setattr(AUTO.NI, "analyze", lambda **kw: called.append(kw))
    assert AUTO.tick()["skipped"] is True
    assert called == []


def test_tick_runs_bounded_batch_of_visible_headlines(tmp_path, monkeypatch):
    monkeypatch.setattr(AUTO, "STATE_PATH", tmp_path / "auto.json")
    AUTO.set_enabled(True)
    called = []
    def fake(**kw):
        called.append(kw)
        return {"ok": True, "analyzed": 3, "impacts": 2}
    monkeypatch.setattr(AUTO.NI, "analyze", fake)
    out = AUTO.tick()
    assert out["ok"] and out["analyzed"] == 3
    assert called[0]["limit"] == 4 and called[0]["only_linked"] is True
    assert AUTO.load()["headlines"] == 3


def test_single_headline_endpoint_requires_identifiers():
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).post("/api/news/impact-analyze", json={})
    assert r.status_code == 422


def test_auto_toggle_endpoint_sets_persisted_state(tmp_path, monkeypatch):
    monkeypatch.setattr(AUTO, "STATE_PATH", tmp_path / "auto.json")
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.get("/api/news/impact-auto").json()["enabled"] is True
    r = client.post("/api/news/impact-auto", json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert AUTO.load()["enabled"] is True
    bad = client.post("/api/news/impact-auto", json={"enabled": "yes"})
    assert bad.status_code == 422


def test_analyze_one_writes_only_that_headline(tmp_path):
    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "a", "افزایش نرخ فولاد"))
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "b", "خبر دیگری"))
    con.commit()
    con.close()

    def client(prompt, schema):
        return {"results": [{"i": 1, "impacts": [{
            "symbol": "فولاد", "direction": "positive", "magnitude": 0.6,
            "confidence": 0.8, "reason": "افزایش نرخ فروش",
            "analysis": "حاشیه سود شرکت بالا میرود و اثر آن در گزارش آتی دیده میشود.",
        }]}]}

    out = NI.analyze_one(channel="irna", message_id="a", client=client,
                         db_path=path)
    assert out["ok"] and out["analyzed"] == 1 and len(out["impacts"]) == 1
    dbcon = sqlite3.connect(path)
    assert dbcon.execute("SELECT COUNT(*) FROM news_impact_run").fetchone()[0] == 1
    assert dbcon.execute("SELECT symbol FROM news_impact").fetchone()[0] == "فولاد"
    again = NI.analyze_one(channel="irna", message_id="a", client=client,
                           db_path=path)
    assert again["already"] is True and again["analyzed"] == 0
    dbcon.close()


def test_pending_count_tracks_visible_headlines_only(tmp_path):
    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "a", "خبر بورسی"))
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "b", "خبر عمومی"))
    con.execute("INSERT INTO news_symbols"
                " (channel,message_id,symbol,source,confidence)"
                " VALUES (?,?,?,?,?)", ("irna", "a", "فولاد", "model", 0.9))
    con.commit()
    assert NI.pending_count(con) == 1
    assert NI.status(db_path=path)["pending"] == 1
    con.execute("INSERT INTO news_impact_run (channel,message_id,source,model)"
                " VALUES (?,?,?,?)", ("irna", "a", "model", "qwen3.5:4b"))
    con.commit()
    assert NI.pending_count(con) == 0
    con.close()
