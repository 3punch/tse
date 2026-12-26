"""News-impact feedback: per-user verdicts on stored impact analyses."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live import api_news_impact as API
from live import db, news_impact as NI


def _db_with_impact(tmp_path):
    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "m1", "افزایش نرخ فروش فولاد اعلام شد"))
    con.commit()
    con.close()

    def client(prompt, schema):
        return {"results": [{"i": 1, "impacts": [{
            "symbol": "فولاد", "direction": "positive",
            "magnitude": 0.7, "confidence": 0.8,
            "reason": "قیمت محصول بالا میرود",
            "analysis": "افزایش نرخ فروش حاشیه سود را بالا میبرد.",
        }]}]}

    NI.analyze(client=client, only_linked=False, db_path=path)
    return path


def _client(tmp_path, monkeypatch):
    path = _db_with_impact(tmp_path)
    real_connect = db.connect
    monkeypatch.setattr(API.db, "connect", lambda *a, **k: real_connect(path))
    app = FastAPI()
    app.include_router(API.router)
    return TestClient(app)


def test_feedback_records_and_replaces_verdict(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    body = {"channel": "irna", "message_id": "m1", "symbol": "فولاد",
            "verdict": "correct", "note": "دلیل تحلیل درست بود"}
    r = client.post("/api/news/impacts/feedback", json=body)
    assert r.status_code == 200
    assert r.json()["counts"] == {"correct": 1, "wrong": 0}

    # Same user re-submits: replaces instead of double-counting.
    body["verdict"] = "wrong"
    r = client.post("/api/news/impacts/feedback", json=body)
    assert r.status_code == 200
    assert r.json()["counts"] == {"correct": 0, "wrong": 1}


def test_feedback_rejects_bad_verdict_and_unknown_impact(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    base = {"channel": "irna", "message_id": "m1", "symbol": "فولاد"}
    r = client.post("/api/news/impacts/feedback", json={**base, "verdict": "meh"})
    assert r.status_code == 422
    r = client.post("/api/news/impacts/feedback",
                    json={**base, "symbol": "فملی", "verdict": "correct"})
    assert r.status_code == 422
    r = client.post("/api/news/impacts/feedback",
                    json={"channel": "irna", "verdict": "correct"})
    assert r.status_code == 422


def test_frontend_wires_feedback_buttons_to_the_endpoint():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bundle_src = ""
    for mod in sorted((root / "live" / "static" / "modules").glob("*.js")):
        bundle_src += mod.read_text(encoding="utf-8")
    assert "data-feedback" in bundle_src
    assert "/api/news/impacts/feedback" in bundle_src
    assert "sendImpactFeedback" in bundle_src
