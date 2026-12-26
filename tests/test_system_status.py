"""/api/system/status checklist and /api/overview ETag handling."""

from __future__ import annotations

from fastapi.testclient import TestClient
from starlette.requests import Request

from live import api, db, system_status as SS


def _tmp_db(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    db.init(path)
    real_connect = db.connect
    monkeypatch.setattr(api.db, "connect", lambda: real_connect(path))
    monkeypatch.setattr(SS, "ollama_probe",
                        lambda force=False: {"ok": True, "detail": "reachable",
                                             "cached": False})
    return path


def test_system_status_endpoint_reports_each_subsystem(tmp_path, monkeypatch):
    _tmp_db(tmp_path, monkeypatch)
    r = TestClient(api.app).get("/api/system/status")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["database"]["integrity"] == "ok"
    assert body["database"]["instruments"] == 0
    assert body["ollama"]["ok"] is True
    assert "data_freshness" in body and "workers" in body
    assert "universe_candidates" in body and "backups" in body
    assert body["workers"]["engine_collects_quotes"] in (True, False)


def test_overview_etag_roundtrip(monkeypatch):
    monkeypatch.setattr(api, "overview", lambda: {"x": 1, "fa": "فولاد"})
    scope = {"type": "http", "method": "GET", "path": "/api/overview",
             "headers": []}
    first = api.api_overview(Request(scope))
    assert first.status_code == 200
    etag = first.headers["ETag"]
    assert etag

    scope304 = {"type": "http", "method": "GET", "path": "/api/overview",
                "headers": [(b"if-none-match", etag.encode())]}
    second = api.api_overview(Request(scope304))
    assert second.status_code == 304
    assert second.headers["ETag"] == etag

    # Content change -> new ETag -> full 200 again.
    monkeypatch.setattr(api, "overview", lambda: {"x": 2})
    third = api.api_overview(Request(scope304))
    assert third.status_code == 200
    assert third.headers["ETag"] != etag
