"""Codal display feed: bounded upstream failure and honest stale fallback."""

from __future__ import annotations

from live import codal as C


LETTERS = [{
    "TracingNo": "123", "Symbol": "فولاد", "CompanyName": "فولاد مبارکه",
    "Title": "اطلاعیهٔ تست", "LetterCode": "L-1",
    "SentDateTime": "1405/09/21 09:00:00",
    "PublishDateTime": "1405/09/21 10:00:00",
    "Url": "/Report/Letter/123", "HasHtml": True,
}]


def test_success_writes_disk_cache(tmp_path, monkeypatch):
    cache = tmp_path / "codal.json"
    monkeypatch.setattr(C, "CACHE_FILE", cache)
    monkeypatch.setattr(C, "_get_json", lambda params: LETTERS)
    C._cache.clear()
    first = C.fetch_news(symbols=["فولاد"], days=7)
    assert first["ok"] and first["items"] and not first["stale"]
    assert cache.exists()


def test_upstream_failure_serves_clearly_stale_snapshot(tmp_path, monkeypatch):
    cache = tmp_path / "codal.json"
    monkeypatch.setattr(C, "CACHE_FILE", cache)
    monkeypatch.setattr(C, "_get_json", lambda params: LETTERS)
    C._cache.clear()
    C.fetch_news(symbols=["فولاد"], days=7)

    def offline(params):
        raise RuntimeError("offline")

    monkeypatch.setattr(C, "_get_json", offline)
    C._cache.clear()
    out = C.fetch_news(symbols=["فولاد"], days=7)
    assert out["ok"] is True
    assert out["stale"] is True and out["degraded"] is True
    assert out["items"][0]["title"] == "اطلاعیهٔ تست"
    assert "offline" in out["detail"]


def test_no_cache_failure_is_honestly_degraded(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_FILE", tmp_path / "missing.json")
    def offline(params):
        raise RuntimeError("offline")
    monkeypatch.setattr(C, "_get_json", offline)
    C._cache.clear()
    out = C.fetch_news(symbols=["فولاد"], days=7)
    assert out["ok"] is False and out["items"] == []
    assert out["symbols"] == ["فولاد"]
    assert out["stale"] is False
