"""Codal disclosures are display-only: mocked HTTP, no DB, no ranking fields."""

from __future__ import annotations

import json

import pytest
import requests

from live import codal


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _letter(tracing="1", symbol="فولاد", date="۱۴۰۵/۰۹/۱۴ ۱۵:۲۳:۰۸",
            title="اطلاعیهٔ تست"):
    return {
        "TracingNo": tracing, "Symbol": symbol, "CompanyName": "شرکت تست",
        "Title": title, "LetterCode": "1234", "SentDateTime": date,
        "PublishDateTime": date, "Url": "/Reports/Decision.aspx?LetterSerial=x",
        "HasHtml": True, "HasExcel": False, "HasPdf": False,
        "IsAttacker": False,
    }


@pytest.fixture(autouse=True)
def _clean_cache(tmp_path, monkeypatch):
    """Never read the live disclosure snapshot left by a real fetch."""
    codal._cache.clear()
    codal._last_call[0] = 0.0
    monkeypatch.setattr(codal.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(codal, "CACHE_FILE", tmp_path / "codal.json")


def test_fetch_filters_symbols_and_normalises_dates(monkeypatch):
    seen = {}

    def _get(url, params, headers, timeout):
        seen.update(params)
        letters = [_letter(), _letter("2", "وبملت")]
        return _Response({"Total": len(letters), "Page": 1,
                          "Letters": [x for x in letters
                                      if x["Symbol"] == params.get("Symbol")]})

    monkeypatch.setattr(codal.requests, "get", _get)
    out = codal.fetch_news(symbols="فولاد", days=7)
    assert out["ok"] and not out["degraded"]
    assert [i["symbol"] for i in out["items"]] == ["فولاد"]
    item = out["items"][0]
    assert item["published_at_jalali"] == "1405/09/14 15:23:08"
    assert item["published_at"].startswith("2026-12-05")
    assert "IsAttacker" not in item
    assert seen["FromDate"].startswith("14")
    assert seen["search"] == "true"
    assert seen["Symbol"] == "فولاد"
    assert "score" not in json.dumps(out, ensure_ascii=False)


def test_duplicate_tracing_keeps_newest(monkeypatch):
    old = _letter("9", date="۱۴۰۵/۰۹/۱۰ ۰۹:۰۰:۰۰", title="قدیمی")
    new = _letter("9", date="۱۴۰۵/۰۹/۱۴ ۱۵:۲۳:۰۸", title="جدید")
    monkeypatch.setattr(codal.requests, "get",
                        lambda *a, **k: _Response({"Letters": [old, new]}))
    out = codal.fetch_news(symbols="فولاد")
    assert len(out["items"]) == 1
    assert out["items"][0]["title"] == "جدید"


def test_ttl_cache_avoids_second_request(monkeypatch):
    calls = []

    def _get(*args, **kwargs):
        calls.append(1)
        return _Response({"Letters": [_letter()]})

    monkeypatch.setattr(codal.requests, "get", _get)
    codal.fetch_news(symbols="فولاد")
    codal.fetch_news(symbols="فولاد")
    assert len(calls) == 1


def test_timeout_degrades_without_raising(monkeypatch):
    def _get(*args, **kwargs):
        raise requests.Timeout("upstream down")

    monkeypatch.setattr(codal.requests, "get", _get)
    out = codal.fetch_news(symbols="فولاد")
    assert out["ok"] is False and out["degraded"] is True
    assert out["items"] == []
    # The UI shows a friendly line; the technical cause stays in `detail` so a
    # Persian-speaking user never reads a raw SSL/timeout string.
    assert "upstream down" in out["detail"]
    assert "Timeout" not in out["error"]


def test_no_database_access(monkeypatch):
    def _no_db(*args, **kwargs):
        raise AssertionError("Codal must never touch the database")

    from live import db
    monkeypatch.setattr(db, "connect", _no_db)
    monkeypatch.setattr(codal.requests, "get",
                        lambda *a, **k: _Response({"Letters": [_letter()]}))
    assert codal.fetch_news(symbols="فولاد")["ok"] is True


def test_invalid_days_are_rejected():
    with pytest.raises(ValueError):
        codal.fetch_news(days=0)
    with pytest.raises(ValueError):
        codal.fetch_news(days=99)


def test_endpoint_shape_and_validation(monkeypatch):
    from fastapi.testclient import TestClient
    from live import api

    monkeypatch.setattr(
        codal, "fetch_news",
        lambda symbols=None, days=7: {"ok": True, "view": "codal_news",
                                      "items": [], "degraded": False})
    client = TestClient(api.app)          # no lifespan
    r = client.get("/api/codal/news", params={"symbols": "فولاد", "days": 7})
    assert r.status_code == 200 and r.json()["view"] == "codal_news"
    assert client.get("/api/codal/news", params={"days": 99}).status_code == 422
