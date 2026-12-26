"""Persian neural TTS: text cleanup, caching, API auth, briefing and UI hooks."""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from live import api, api_tts, auth, tts

ROOT = Path(__file__).resolve().parents[1]
MP3_BYTES = b"ID3\x03\x00" + b"\x00" * 2000


@pytest.fixture
def fake_tts(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "CACHE_DIR", tmp_path / "tts_cache")
    monkeypatch.setattr(auth, "ENABLED", False)
    state = {"calls": [], "fail": False}

    class FakeCommunicate:
        def __init__(self, text, voice, rate=None):
            self.text = text
            self.voice = voice
            state["calls"].append((text, voice, rate))

        async def save(self, path):
            if state["fail"]:
                raise OSError("simulated tts network failure")
            Path(path).write_bytes(MP3_BYTES)

    mod = types.ModuleType("edge_tts")
    mod.Communicate = FakeCommunicate
    monkeypatch.setitem(sys.modules, "edge_tts", mod)
    return state


def test_clean_for_speech_produces_natural_persian_prose():
    raw = "**فولاد** | تغییر +2.5% و قیمت 1,250,000 ریال\n- شستا -1.2٪ 🔥"
    clean = tts.clean_for_speech(raw)
    for ch in ("*", "|", "🔥", "%", "٪", "\n"):
        assert ch not in clean
    assert "درصد" in clean and "ممیز" in clean and "مثبت" in clean and "منفی" in clean
    assert "۱۲۵۰۰۰۰" in clean
    assert all(c not in clean for c in "0123456789")

    long_clean = tts.clean_for_speech("واژه آزمایشی " * 500)
    assert len(long_clean) <= tts.MAX_TEXT_CHARS and long_clean.endswith(".")


def test_api_tts_synthesizes_and_caches_per_voice(fake_tts):
    client = TestClient(api.app)
    r1 = client.post("/api/tts", json={"text": "فولاد امروز رشد کرد", "voice": "dilara"})
    assert r1.status_code == 200 and r1.headers["content-type"].startswith("audio/mpeg")
    assert r1.content == MP3_BYTES and r1.headers["x-tts-cached"] == "0"

    r2 = client.post("/api/tts", json={"text": "فولاد امروز رشد کرد", "voice": "dilara"})
    assert r2.status_code == 200 and r2.headers["x-tts-cached"] == "1"
    assert r2.content == MP3_BYTES and len(fake_tts["calls"]) == 1

    r3 = client.post("/api/tts", json={"text": "فولاد امروز رشد کرد", "voice": "farid"})
    assert r3.status_code == 200 and len(fake_tts["calls"]) == 2


def test_api_tts_validates_voice_and_text(fake_tts):
    client = TestClient(api.app)
    assert client.post("/api/tts", json={"text": "سلام", "voice": "english"}).status_code == 422
    assert client.post("/api/tts", json={"text": "🔥 ✨", "voice": "dilara"}).status_code == 422
    assert fake_tts["calls"] == []


def test_provider_outage_returns_503_and_leaves_no_temp_files(fake_tts):
    fake_tts["fail"] = True
    client = TestClient(api.app)
    r = client.post("/api/tts", json={"text": "آزمایش صدا", "voice": "dilara"})
    assert r.status_code == 503 and "دسترس" in r.json()["detail"]
    assert list(tts.CACHE_DIR.glob("*")) == []


def test_concurrent_synthesis_same_text_leaves_one_valid_file(fake_tts):
    async def run():
        return await asyncio.gather(
            tts.synthesize("همزمان فولاد", "farid"),
            tts.synthesize("همزمان فولاد", "farid"),
        )
    results = asyncio.run(run())
    assert all(data == MP3_BYTES for data, _ in results)
    files = list(tts.CACHE_DIR.iterdir())
    assert len(files) == 1 and files[0].suffix == ".mp3"


def test_briefing_text_and_full_speech_pipeline(fake_tts, monkeypatch):
    monkeypatch.setattr(api_tts, "_market_regime", lambda: {
        "current": {"label": "صعودی", "breadth_pct": 61.4}})
    monkeypatch.setattr(api_tts, "_user_watchlist", lambda uid: ["فولاد", "شستا"])
    monkeypatch.setattr(api_tts, "_watchlist_rows", lambda syms: [
        ["فولاد", 100, 2.34, 10], ["شستا", 50, -1.2, 5]])

    client = TestClient(api.app)
    r = client.get("/api/tts/briefing-text")
    assert r.status_code == 200 and r.json()["ok"] is True
    text = r.json()["text"]
    assert "فولاد" in text and "شستا" in text and "مثبت" in text and "منفی" in text
    assert "|" not in text and "%" not in text

    spoken = client.post("/api/tts", json={"text": text, "voice": "farid"})
    assert spoken.status_code == 200 and spoken.content == MP3_BYTES


def test_briefing_degrades_gracefully_without_db_data(fake_tts, monkeypatch):
    def boom():
        raise RuntimeError("no sessions in bars_daily")
    monkeypatch.setattr(api_tts, "_market_regime", boom)
    monkeypatch.setattr(api_tts, "_user_watchlist", lambda uid: [])
    r = TestClient(api.app).get("/api/tts/briefing-text")
    assert r.status_code == 200 and "در دسترس نیست" in r.json()["text"]


def test_tts_routes_require_login_when_auth_enabled(fake_tts, monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", True)
    client = TestClient(api.app)
    assert client.post("/api/tts", json={"text": "سلام"}).status_code == 401
    assert client.get("/api/tts/briefing-text").status_code == 401


def test_voice_ui_controls_and_csp_allow_blob_audio():
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    for marker in ("id=\"copilot-speak-btn\"", "id=\"copilot-autospeak\"",
                   "id=\"voice-alerts-toggle\"", "id=\"voice-alerts-test\"",
                   "id=\"briefing-speak-btn\"", "tts-voice-select"):
        assert marker in html
    # Asset stamps are content hashes (scripts/build_frontend.py): present
    # and consistent is the contract, not one particular release string.
    import re
    stamps = set(re.findall(r"\?v=([A-Za-z0-9]+)", html))
    assert len(stamps) == 1, f"asset stamps diverged: {stamps}"

    bundled = (ROOT / "live" / "static" / "app.js").read_text(encoding="utf-8")
    assert "window.tseSpeak" in bundled and "/api/tts/briefing-text" in bundled
    assert "media-src 'self' blob:" in api._SECURITY_HEADERS["Content-Security-Policy"]
    assert "microphone=(self)" in api._SECURITY_HEADERS["Permissions-Policy"]
