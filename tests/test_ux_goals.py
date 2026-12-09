"""Tests for goal-oriented UX presets and unsaved preview endpoint."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from live import strategies
from live.api import app


@pytest.fixture
def settings_file(tmp_path):
    """The settings file these tests are allowed to touch."""
    return tmp_path / "user_settings.json"


@pytest.fixture
def client(settings_file, tmp_path, monkeypatch):
    """No lifespan, temp DB, temp settings.

    `with TestClient(app)` used to run the real startup (db.init on
    live/paper.db, backfill, symbols.rebuild, engine.loop -> tsetmc.snapshot).
    It also made these tests read the developer's real
    configs/user_settings.json, so "the preview did not save" was measured
    against a production file. Starlette runs lifespan only inside
    `TestClient.__enter__`, so a client built without `with` serves requests
    through the real app with no startup work.
    """
    from live import db, engine
    from live.sources import tsetmc

    db_path = tmp_path / "paper.db"
    db.init(db_path)
    real_connect, real_session = db.connect, db.session
    # db.init/connect/session bind their DB_PATH default at import time, so the
    # module functions must be patched; changing the constant alone does nothing.
    monkeypatch.setattr(db, "init", lambda *a, **k: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(db_path))

    settings_file.write_text(json.dumps({"sleeve": 0.25}), encoding="utf-8")
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings_file)

    def _no_market(*a, **k):
        raise AssertionError("test isolation breached: live market access")

    monkeypatch.setattr(tsetmc, "snapshot", _no_market)
    engine_calls: list[tuple] = []
    monkeypatch.setattr(engine, "loop",
                        lambda *a, **k: engine_calls.append((a, k)))
    yield TestClient(app)          # no `with`: the real lifespan must not run
    assert engine_calls == [], "engine.loop was started by the test suite"


def test_goal_presets_are_valid_and_never_live():
    assert strategies.GOALS
    for g in strategies.GOALS:
        assert g["label"] and g["plain"] and g["honest_note"]
        assert g["patch"]
        for key, value in g["patch"].items():
            ok, why = strategies.validate(key, value)
            assert ok, (g["id"], key, why)
        assert g["patch"].get("trading_enabled", False) is False


def test_config_exposes_goals(client):
    d = client.get("/api/config").json()
    assert [g["id"] for g in d["goals"]] == [g["id"] for g in strategies.GOALS]


def test_preview_validates_without_saving(monkeypatch, client, settings_file):
    from live import benchmark
    captured = {}

    def fake(patch, window="all"):
        captured.update(patch=patch, window=window)
        return {"ok": True, "arms": [], "preview": {"unsaved": True}}

    monkeypatch.setattr(benchmark, "preview_settings", fake)
    before = strategies.load_settings()
    on_disk = settings_file.read_bytes()
    bad = client.post("/api/config/preview", json={"patch": {"quantile": 9}})
    assert bad.status_code == 422
    good = client.post("/api/config/preview", json={
        "patch": {"rebalance_sessions": 40, "sleeve": 0.25},
        "window": "all",
    })
    assert good.status_code == 200
    assert good.json()["preview"]["unsaved"] is True
    assert captured["patch"]["sleeve"] == 0.25
    assert strategies.load_settings() == before
    # Not even a rewrite: preview must leave the settings file byte-identical.
    assert settings_file.read_bytes() == on_disk
