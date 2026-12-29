"""Scenario forecast: validation, clamping, projection and job lifecycle."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from live import api, forecast as FC


def _scenarios():
    return [
        {"id": "war", "label": "احتمال جنگ ایران و آمریکا در هفته آینده", "probability": 20},
        {"id": "usd", "label": "گرون شدن دلار", "probability": 50},
        {"id": "sanctions", "label": "تشدید تحریم ها", "probability": 40},
    ]


def test_validate_request_rejects_bad_input():
    ok = FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": _scenarios()})
    assert ok["symbol"] == "فولاد" and ok["horizon"] == 10 and len(ok["scenarios"]) == 3

    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "ناموجود", "horizon": 10, "scenarios": _scenarios()})
    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "فولاد", "horizon": 7, "scenarios": _scenarios()})
    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": []})
    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": [
            {"label": "x", "probability": 120}]})
    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": [
            {"label": "   ", "probability": 10}]})
    with pytest.raises(ValueError):
        FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": [
            {"label": "x", "probability": True}]})


def test_parse_model_output_clamps_every_number_and_weights_by_probability():
    ctx = {
        "symbol": "فولاد", "name": "فولاد مبارکه اصفهان", "sector": "فلزات اساسی",
        "as_of": "2026-12-20", "last_price": 6000.0,
        "history": [{"date": "2026-12-20", "close": 6000.0}],
        "stats": {}, "_vol20": 0.03,
    }
    req = FC.validate_request({"symbol": "فولاد", "horizon": 10, "scenarios": _scenarios()})
    raw = json.dumps({
        "base_drift_pct": -50,
        "scenarios": [
            {"id": "war", "impact_pct": -99, "why": "ریسک نظامی"},
            {"id": "usd", "impact_pct": 6.5, "why": "صادرات"},
            {"id": "sanctions", "impact_pct": "bad", "why": ""},
        ],
        "narrative": "فشار ترکیبی روی هزینه ها",
        "invalidation": "اگر تحریم برداشته شود",
        "confidence": "wild",
    }, ensure_ascii=False)
    out = FC.parse_model_output(raw, ctx, req)
    by = {s["id"]: s for s in out["scenarios"]}
    assert by["war"]["impact_pct"] == -15.0
    assert by["usd"]["impact_pct"] == 6.5
    assert by["sanctions"]["impact_pct"] == 0.0
    assert by["war"]["weighted_pct"] == -3.0
    assert by["usd"]["weighted_pct"] == 3.25
    assert out["base_drift_pct"] == -8.0
    assert out["expected_pct"] == round(-8.0 - 3.0 + 3.25, 2)
    assert out["confidence"] == "low"
    assert len(out["projection"]) == 10
    for p in out["projection"]:
        assert p["low"] <= p["expected"] <= p["high"]
        assert p["date"]
    assert out["scenarios"][0]["direction"] == "down"
    assert out["scenarios"][1]["direction"] == "up"


def test_parse_model_output_accepts_fenced_json_and_rejects_garbage():
    ctx = {
        "symbol": "فولاد", "name": "فولاد", "sector": "فلزات اساسی",
        "as_of": "2026-12-20", "last_price": 1000.0,
        "history": [{"date": "2026-12-20", "close": 1000.0}],
        "stats": {}, "_vol20": 0.02,
    }
    req = FC.validate_request({"symbol": "فولاد", "horizon": 5, "scenarios": _scenarios()})
    fenced = "```json\n" + json.dumps({"base_drift_pct": 0, "scenarios": [],
                                       "narrative": "x", "invalidation": "y",
                                       "confidence": "medium"}) + "\n```"
    out = FC.parse_model_output(fenced, ctx, req)
    assert out["expected_pct"] == 0.0 and out["confidence"] == "medium"
    with pytest.raises(ValueError):
        FC.parse_model_output("not json at all", ctx, req)


def test_forecast_context_route_returns_defaults_and_history():
    c = TestClient(api.app)
    r = c.get("/api/forecast/context", params={"symbol": "فولاد"})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] and d["symbol"] == "فولاد"
    assert len(d["history"]) >= 10
    ids = [s["id"] for s in d["default_scenarios"]]
    assert ids == ["war", "usd", "sanctions"]
    assert d["horizons"] == [5, 10, 20]
    assert "score" not in d
    assert c.get("/api/forecast/context", params={"symbol": "ناموجود"}).status_code == 422


def test_forecast_job_lifecycle_with_fake_model(monkeypatch):
    monkeypatch.setattr(FC, "call_ollama", lambda messages: json.dumps({
        "base_drift_pct": 1.0,
        "scenarios": [
            {"id": "war", "impact_pct": -8, "why": "ریسک نظامی"},
            {"id": "usd", "impact_pct": 5, "why": "صادرکننده"},
            {"id": "sanctions", "impact_pct": -3, "why": "محدودیت فروش"},
        ],
        "narrative": "روایت آزمایشی",
        "invalidation": "ابطال آزمایشی",
        "confidence": "medium",
    }, ensure_ascii=False))

    c = TestClient(api.app)
    bad = c.post("/api/forecast/analyze", json={"symbol": "فولاد", "horizon": 7,
                                                 "scenarios": _scenarios()})
    assert bad.status_code == 422

    started = c.post("/api/forecast/analyze", json={
        "symbol": "فولاد", "horizon": 5, "scenarios": _scenarios()})
    assert started.status_code == 200
    job_id = started.json()["job_id"]
    status = None
    for _ in range(100):
        status = c.get(f"/api/forecast/analyze/{job_id}").json()
        if status["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert status["status"] == "done", status
    res = status["result"]
    assert res["expected_pct"] == round(1.0 - 0.2 * 8 + 0.5 * 5 - 0.4 * 3, 2)
    assert len(res["projection"]) == 5
    assert res["narrative"] == "روایت آزمایشی"
    assert c.get("/api/forecast/analyze/does-not-exist").status_code == 404


def test_kaggle_forecast_cache_used_when_fresh_and_skipped_when_stale(monkeypatch, tmp_path):
    import sqlite3

    db_file = tmp_path / "kaggle_cache.db"
    con = sqlite3.connect(db_file)
    con.execute("CREATE TABLE kaggle_forecast ("
                "key TEXT PRIMARY KEY, model TEXT, symbol TEXT, horizon INTEGER,"
                " as_of TEXT, last_price REAL, raw TEXT)")
    ctx = {
        "symbol": "فولاد", "name": "فولاد مبارکه اصفهان", "sector": "فلزات اساسی",
        "as_of": "2026-12-29", "last_price": 6680.0,
        "history": [{"date": "2026-12-29", "close": 6680.0}],
        "stats": {}, "_vol20": 0.03,
    }
    payload = {"symbol": "فولاد", "horizon": 20, "scenarios": _scenarios()}
    req = FC.validate_request(payload)
    raw = json.dumps({
        "base_drift_pct": 2.0,
        "scenarios": [{"id": s["id"], "impact_pct": 4.0, "why": "کگل"} for s in req["scenarios"]],
        "narrative": "روایت مدل قدرتمند", "invalidation": "تغییر دلار",
        "confidence": "high",
    }, ensure_ascii=False)
    con.execute("INSERT INTO kaggle_forecast VALUES (?,?,?,?,?,?,?)",
                (FC.request_key(req), "qwen3:14b", "فولاد", 20,
                 ctx["as_of"], ctx["last_price"], raw))
    con.commit()
    con.close()

    from live import db

    monkeypatch.setattr(db, "connect", lambda: sqlite3.connect(db_file))
    monkeypatch.setattr(FC, "symbol_context", lambda symbol: ctx)
    monkeypatch.setattr(FC, "call_ollama", lambda messages: pytest.fail("local LLM should not run"))

    out = FC.run_forecast(payload)
    assert out["source"] == "kaggle"
    assert out["model"] == "kaggle/qwen3:14b"
    assert out["narrative"] == "روایت مدل قدرتمند"

    # A cached answer from a different price/date must never be served.
    con = sqlite3.connect(db_file)
    con.execute("UPDATE kaggle_forecast SET last_price = 1.0")
    con.commit()
    con.close()
    local_raw = json.dumps({
        "base_drift_pct": 0, "scenarios": [], "narrative": "محلی",
        "invalidation": "x", "confidence": "low",
    }, ensure_ascii=False)
    monkeypatch.setattr(FC, "call_ollama", lambda messages: local_raw)
    out2 = FC.run_forecast(payload)
    assert out2["source"] == "local"
    assert out2["model"] == FC.OLLAMA_MODEL
