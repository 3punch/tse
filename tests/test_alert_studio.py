"""Smart alert studio: Persian -> validated rule -> panel notification."""

from __future__ import annotations

from datetime import datetime

import pytest

from live import alert_studio as S

UNI = ["فولاد", "وبملت", "شبندر"]


def test_fallback_parses_price_rsi_percent_and_calendar():
    p = S.fallback_parse("اگر قیمت فولاد بالای ۵۰۰۰ رفت خبرم کن", UNI)
    assert p["status"] == "ok"
    assert p["rule"]["when"]["all"][0] == {
        "type": "price", "symbol": "فولاد", "op": ">=", "value": 5000.0}
    r = S.fallback_parse("RSI فولاد زیر ۳۰ شد خبر بده", UNI)
    assert r["rule"]["when"]["all"][0]["name"] == "rsi14"
    assert r["rule"]["when"]["all"][0]["op"] == "<="
    c = S.fallback_parse("اگر وبملت ۵ درصد افت کرد", UNI)
    assert c["rule"]["when"]["all"][0]["type"] == "change_pct"
    assert c["rule"]["when"]["all"][0]["value"] == -5.0
    d = S.fallback_parse("تاریخ ۱۴۰۵-۰۹-۲۴ به من یادآوری کن", UNI)
    assert d["rule"]["when"]["all"][0] == {"type": "calendar", "date": "1405-09-24"}


def test_fallback_asks_when_symbol_or_condition_missing():
    assert S.fallback_parse("قیمت بالای ۵۰۰۰ رفت خبرم کن", UNI)["status"] == "needs_clarification"
    assert S.fallback_parse("فولاد را زیر نظر داشته باش", UNI)["status"] == "needs_clarification"


def test_llm_result_is_still_validated():
    def fake(prompt, schema):
        assert "فولاد" in prompt
        return {"status": "ok", "rule": {
            "name": "شکست سقف", "when": {"all": [
                {"type": "pattern", "symbol": "فولاد",
                 "name": "near_high_20", "op": ">=", "value": 0.98}]}}}

    out = S.compile_text("فولاد نزدیک سقف ۲۰ روزه شد", UNI, client=fake,
                         use_llm=True)
    assert out["status"] == "ok" and out["engine"] == "llm"
    assert out["rule"]["when"]["all"][0]["type"] == "pattern"


def test_llm_clarification_is_returned():
    def fake(prompt, schema):
        return {"status": "needs_clarification", "question": "قیمت به تومان است یا ریال؟"}

    out = S.compile_text("فولاد ۵۰۰۰ شد", UNI, client=fake, use_llm=True)
    assert out["status"] == "needs_clarification"
    assert "تومان" in out["question"]


def test_validation_rejects_unknown_symbol_and_indicator():
    with pytest.raises(S.AlertStudioError):
        S.validate_rule({"when": {"all": [
            {"type": "price", "symbol": "ناشناس", "op": ">=", "value": 10}]}}, UNI)
    with pytest.raises(S.AlertStudioError):
        S.validate_rule({"when": {"all": [
            {"type": "indicator", "symbol": "فولاد",
             "name": "magic", "op": ">=", "value": 1}]}}, UNI)


def test_evaluate_price_rsi_calendar_and_cooldown():
    rule = S.validate_rule({"name": "تست", "cooldown_h": 12, "when": {"all": [
        {"type": "price", "symbol": "فولاد", "op": ">=", "value": 5000},
        {"type": "indicator", "symbol": "فولاد", "name": "rsi14",
         "op": "<=", "value": 30}]}}, UNI)
    snap = {"فولاد": {"close": 5100, "rsi14": 25}}
    ok, obs = S.evaluate_rule(rule, snap, today_jalali="1405-09-24")
    assert ok and len(obs) == 2
    data = {"rules": [rule], "notifications": []}
    data, fired = S.evaluate_rules(data, snap, user_id="local",
                                   today_jalali="1405-09-24",
                                   now=datetime(2026, 12, 15, 10, 0))
    assert len(fired) == 1 and fired[0]["read"] is False
    data, fired2 = S.evaluate_rules(data, snap, user_id="local",
                                    today_jalali="1405-09-24",
                                    now=datetime(2026, 12, 15, 11, 0))
    assert fired2 == []  # inside cooldown
    cal = S.validate_rule({"when": {"all": [{"type": "calendar",
                                             "date": "1405-09-24"}]}}, UNI)
    assert S.evaluate_rule(cal, {}, today_jalali="1405-09-24")[0] is True
    assert S.evaluate_rule(cal, {}, today_jalali="1405-09-25")[0] is False


def test_user_isolation_and_read_marking():
    data = {"rules": [], "notifications": []}
    data, r1 = S.add_rule(data, {"name": "a", "when": {"all": [
        {"type": "price", "symbol": "فولاد", "op": ">=", "value": 1}]}},
        user_id="u1", universe=UNI)
    data, r2 = S.add_rule(data, {"name": "b", "when": {"all": [
        {"type": "price", "symbol": "فولاد", "op": ">=", "value": 1}]}},
        user_id="u2", universe=UNI)
    assert [r["id"] for r in S.user_rules(data, "u1")] == [r1["id"]]
    snap = {"فولاد": {"close": 10}}
    data, fired = S.evaluate_rules(data, snap, user_id="u1",
                                   today_jalali="1405-09-24", persist=True)
    assert len(fired) == 1 and S.user_notifications(data, "u2") == []
    data, changed = S.mark_notifications(data, user_id="u1", all_read=True)
    assert changed == 1 and S.user_notifications(data, "u1", unread_only=True) == []


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from live import api_features as F

    monkeypatch.setattr(F, "ALERT_STUDIO_PATH", tmp_path / "studio.json")
    monkeypatch.setattr(F, "_universe", lambda: UNI)
    monkeypatch.setattr(F, "_today_jalali", lambda: "1405-09-24")
    monkeypatch.setattr(F, "_studio_snapshots", lambda syms: (
        {"فولاد": {"close": 5100, "rsi14": 25, "ret": 0.02}}, []))
    app = FastAPI()
    app.include_router(F.router)
    return TestClient(app)


def test_api_compile_add_test_evaluate_and_notifications(client):
    r = client.post("/api/alert-studio/compile", json={
        "text": "اگر قیمت فولاد بالای ۵۰۰۰ رفت خبرم کن", "use_llm": False})
    assert r.status_code == 200 and r.json()["status"] == "ok"
    rule = r.json()["rule"]
    rule.pop("id", None)
    r = client.post("/api/alert-studio/rules", json=rule)
    assert r.status_code == 200
    rid = r.json()["rule"]["id"]
    assert client.post(f"/api/alert-studio/rules/{rid}/test").json()["would_fire"] is True
    r = client.post("/api/alert-studio/evaluate")
    assert r.json()["count"] == 1
    notes = client.get("/api/alert-studio/notifications").json()
    assert notes["summary"]["unread"] == 1
    client.post("/api/alert-studio/notifications/read", json={"all": True})
    assert client.get("/api/alert-studio/notifications").json()["summary"]["unread"] == 0
    assert client.delete(f"/api/alert-studio/rules/{rid}").status_code == 200
    assert client.delete(f"/api/alert-studio/rules/{rid}").status_code == 404
