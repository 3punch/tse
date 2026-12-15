"""Tests for Codal EPS & forward P/E extraction and route contract."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from live import api
from live import fundamentals as F


@pytest.fixture(autouse=True)
def _no_prod_db_history(monkeypatch):
    monkeypatch.setattr(F, "_history_closes", lambda symbol, limit=250: [])


LETTER = {
    "Symbol": "فولاد",
    "Title": "گزارش پیش\u200cبینی درآمد هر سهم سال مالی منتهی به ۱۴۰۵/۱۲/۲۹",
    "PublishDateTime": "1405/09/20 10:30:00",
    "SentDateTime": "1405/09/20 09:00:00",
    "Url": "/Reports/Decision.aspx?LetterSerial=999",
}


def test_extract_eps_prefers_after_tax_over_before_tax():
    text = (
        "سود هر سهم قبل از کسر مالیات 1,800 ریال\n"
        "سود (زیان) خالص هر سهم پس از کسر مالیات 1,250 ریال\n"
        "EPS 900\n"
    )
    eps, line = F._extract_eps(text)
    assert eps == 1250.0
    assert "پس از کسر مالیات" in line


def test_extract_eps_persian_digits_and_next_line_value():
    text = (
        "سود خالص هر سهم\n"
        "۱٬۴۵۰٫۵\n"
    )
    eps, line = F._extract_eps(text)
    assert eps == 1450.5
    assert "خالص" in line


def test_extract_eps_parens_negative():
    text = "زیان خالص هر سهم پس از کسر مالیات (۳۲۰) ریال\n"
    eps, _ = F._extract_eps(text)
    assert eps == -320.0


def test_extract_eps_no_match_returns_none_and_empty_evidence():
    assert F._extract_eps("آگهی دعوت به مجمع عمومی عادی سالیانه") == (None, "")


def test_is_forecast_title_handles_zwnj_and_rejects_unrelated():
    assert F._is_forecast_title("پیش\u200cبینی درآمد هر سهم دوره ۱۲ ماهه")
    assert F._is_forecast_title("اطلاعات و صورت مالی و پیش بینی عملکرد")
    assert not F._is_forecast_title("آگهی دعوت به مجمع عمومی")
    assert not F._is_forecast_title("درآمد هر سهم واقعی حسابرسی شده")


def test_fetch_happy_path_computes_pe_and_uses_cache(tmp_path, monkeypatch):
    cache = tmp_path / "fundamentals.json"
    monkeypatch.setattr(F, "CACHE_FILE", cache)
    calls = {"search": 0, "detail": 0}

    def fake_search(symbol, days):
        calls["search"] += 1
        return [LETTER]

    def fake_detail(url):
        calls["detail"] += 1
        return {
            "ok": True,
            "text": "سود خالص هر سهم پس از کسر مالیات 1,200 ریال",
        }

    monkeypatch.setattr(F, "_search", fake_search)
    monkeypatch.setattr(F, "_detail", fake_detail)
    monkeypatch.setattr(F, "_latest_close", lambda sym: (6000.0, "2026-12-08"))

    first = F.fetch(symbols=["فولاد"], days=400)
    assert first["ok"] is True
    assert first["stale"] is False and first["degraded"] is False
    row = first["items"][0]
    assert row["symbol"] == "فولاد"
    assert row["eps"] == 1200.0
    assert row["pe"] == 5.0
    assert row["close"] == 6000.0
    assert row["session"] == "2026-12-08"
    assert row["reason"] is None
    assert cache.exists()
    assert calls == {"search": 1, "detail": 1}

    second = F.fetch(symbols=["فولاد"], days=400)
    assert second["items"][0]["pe"] == 5.0
    assert calls == {"search": 1, "detail": 1}


def test_fetch_loss_making_and_missing_price_have_null_pe(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "CACHE_FILE", tmp_path / "fundamentals.json")
    monkeypatch.setattr(F, "_search", lambda s, d: [{**LETTER, "Symbol": s}])
    monkeypatch.setattr(F, "_detail", lambda url: {
        "ok": True,
        "text": "سود خالص هر سهم پس از کسر مالیات (250) ریال",
    })
    monkeypatch.setattr(F, "_latest_close", lambda sym: (5000.0, "2026-12-08"))
    out_loss = F.fetch(symbols=["فولاد"], days=400)
    row = out_loss["items"][0]
    assert row["eps"] == -250.0
    assert row["pe"] is None
    assert row["reason"] == "loss_making"

    monkeypatch.setattr(F, "_detail", lambda url: {
        "ok": True,
        "text": "سود خالص هر سهم پس از کسر مالیات 500 ریال",
    })
    monkeypatch.setattr(F, "_latest_close", lambda sym: (None, None))
    out_noprice = F.fetch(symbols=["فملی"], days=400)
    assert out_noprice["items"][0]["pe"] is None
    assert out_noprice["items"][0]["reason"] == "no_price"


def test_fetch_serves_stale_cache_on_upstream_failure(tmp_path, monkeypatch):
    cache = tmp_path / "fundamentals.json"
    old_ts = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    cache.write_text(json.dumps({
        "فولاد": {
            "eps": 1000.0,
            "eps_line": "سود خالص هر سهم 1000",
            "reason": None,
            "letter": {"title": "گزارش", "url": "/Reports/1", "published_at": "2026-12-01"},
            "checked_at": old_ts,
            "days": 400,
        }
    }), encoding="utf-8")
    monkeypatch.setattr(F, "CACHE_FILE", cache)
    monkeypatch.setattr(F, "_latest_close", lambda sym: (4500.0, "2026-12-08"))

    def offline(sym, days):
        raise RuntimeError("codal unreachable")

    monkeypatch.setattr(F, "_search", offline)
    out = F.fetch(symbols=["فولاد"], days=400)
    assert out["ok"] is True
    assert out["stale"] is True and out["degraded"] is True
    assert "codal unreachable" in out["error"]
    row = out["items"][0]
    assert row["stale"] is True
    assert row["eps"] == 1000.0
    assert row["pe"] == 4.5


def test_fetch_degraded_no_cache_is_honest_and_does_not_cache_failure(tmp_path, monkeypatch):
    cache = tmp_path / "fundamentals.json"
    monkeypatch.setattr(F, "CACHE_FILE", cache)
    monkeypatch.setattr(F, "_latest_close", lambda sym: (4500.0, "2026-12-08"))
    monkeypatch.setattr(F, "_search", lambda s, d: [LETTER])
    monkeypatch.setattr(F, "_detail", lambda url: {"ok": False, "error": "timeout"})

    out = F.fetch(symbols=["فولاد"], days=400)
    assert out["ok"] is True
    assert out["degraded"] is True
    assert out["stale"] is False
    row = out["items"][0]
    assert row["eps"] is None and row["pe"] is None
    assert row["reason"] == "unavailable"
    assert not cache.exists()


def test_fetch_falls_back_to_market_forecasts(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "CACHE_FILE", tmp_path / "fundamentals.json")
    monkeypatch.setattr(F, "_latest_close", lambda sym: (3000.0, "2026-12-08"))
    monkeypatch.setattr(F, "_search", lambda s, d: [])
    monkeypatch.setattr(F, "_market_forecasts", lambda d, dl: [LETTER])
    monkeypatch.setattr(F, "_detail", lambda url: {
        "ok": True, "text": "سود خالص هر سهم پس از کسر مالیات 600 ریال",
    })
    out = F.fetch(symbols=["فولاد"], days=400)
    assert out["items"][0]["eps"] == 600.0
    assert out["items"][0]["pe"] == 5.0


def test_fetch_rejects_out_of_range_days():
    with pytest.raises(ValueError, match="days"):
        F.fetch(symbols=["فولاد"], days=5)
    with pytest.raises(ValueError, match="days"):
        F.fetch(symbols=["فولاد"], days=1000)


def test_fundamentals_route_shape_and_validation(tmp_path, monkeypatch):
    assert "/api/fundamentals" in api.app.openapi()["paths"]
    monkeypatch.setattr(F, "CACHE_FILE", tmp_path / "fundamentals.json")
    monkeypatch.setattr(F, "_latest_close", lambda sym: (5000.0, "2026-12-08"))
    monkeypatch.setattr(F, "_search", lambda s, d: [LETTER])
    monkeypatch.setattr(F, "_detail", lambda url: {
        "ok": True, "text": "سود خالص هر سهم پس از کسر مالیات 1000 ریال",
    })
    client = TestClient(api.app)
    res = client.get("/api/fundamentals?symbols=فولاد&days=400")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True and body["view"] == "fundamentals"
    assert body["items"][0]["pe"] == 5.0

    bad = client.get("/api/fundamentals?days=10")
    assert bad.status_code == 400
