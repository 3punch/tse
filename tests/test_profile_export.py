"""P0: profile persistence, CSV exports and PWA shell."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from live import api, export, profile

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def profile_path(tmp_path, monkeypatch):
    path = tmp_path / "dashboard_profile.json"
    monkeypatch.setattr(profile, "PROFILE_PATH", path)
    return path


def test_profile_roundtrip_and_validation(profile_path):
    saved, errors = profile.save_profile({
        "watchlist": ["فولاد", "وبملت", "فولاد"],
        "controls": {"goal": "calm", "risk": "high", "limit": 8},
    })
    assert errors == [] and saved["watchlist"] == ["فولاد", "وبملت"]
    assert saved["controls"]["risk"] == "high"
    assert profile_path.exists()
    loaded = profile.load_profile()
    assert loaded["watchlist"] == ["فولاد", "وبملت"]

    _, bad = profile.save_profile({"watchlist": ["نماد-بد"]})
    assert any("unknown symbol" in e for e in bad)
    _, bad = profile.save_profile({"controls": {"risk": "wild"}})
    assert bad


def test_profile_does_not_touch_database(profile_path, monkeypatch):
    from live import db
    monkeypatch.setattr(db, "connect",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("db")))
    assert profile.save_profile({"watchlist": ["فولاد"]})[1] == []


def test_profile_endpoints(profile_path):
    client = TestClient(api.app)          # no lifespan
    r = client.get("/api/profile")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = client.put("/api/profile", json={"watchlist": ["فولاد"],
                                        "controls": {"goal": "balanced"}})
    assert r.status_code == 200 and r.json()["watchlist"] == ["فولاد"]
    bad = client.put("/api/profile", json={"watchlist": ["bad"]})
    assert bad.status_code == 422


def test_csv_helpers_have_bom_and_headers():
    a = export.analysis_csv({"symbols": [{"symbol": "فولاد", "reason": "دلیل",
                                          "warnings": ["هشدار"]}]})
    assert a.startswith("\ufeff") and "نماد" in a and "فولاد" in a
    c = export.codal_csv({"items": [{"symbol": "فولاد",
                                     "published_at_jalali": "1405/09/14",
                                     "title": "اطلاعیه"}]})
    assert c.startswith("\ufeff") and "اطلاعیه" in c
    w = export.watchlist_csv(["فولاد", "وبملت"])
    assert w.startswith("\ufeff") and "وبملت" in w


def test_export_endpoints(monkeypatch, profile_path):
    monkeypatch.setattr(api.analysis, "build_simple",
                        lambda con, **kw: {"symbols": [
                            {"symbol": "فولاد", "reason": "دلیل", "warnings": []}]})
    monkeypatch.setattr(api.codal, "fetch_news",
                        lambda symbols=None, days=7: {"items": [
                            {"symbol": "فولاد", "title": "خبر"}]})
    monkeypatch.setattr(api.db, "connect", lambda *a, **k: nullcontext(None))
    client = TestClient(api.app)
    r = client.get("/api/export/analysis.csv")
    assert r.status_code == 200 and r.text.startswith("\ufeff")
    assert "attachment" in r.headers["content-disposition"]
    r = client.get("/api/export/codal.csv", params={"symbols": "فولاد"})
    assert r.status_code == 200 and "خبر" in r.text
    r = client.get("/api/export/watchlist.csv")
    assert r.status_code == 200


def test_pwa_shell_is_served():
    client = TestClient(api.app)
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200 and "همراه سرمایه" in m.text
    s = client.get("/sw.js")
    assert s.status_code == 200
    assert s.headers.get("service-worker-allowed") == "/"
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'rel="manifest"' in html and 'theme-color' in html
    assert (ROOT / "live" / "static" / "icons" / "icon-192.png").is_file()
    assert (ROOT / "live" / "static" / "icons" / "icon-512.png").is_file()
