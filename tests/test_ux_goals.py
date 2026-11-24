"""Tests for goal-oriented UX presets and unsaved preview endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from live import strategies
from live.api import app


def test_goal_presets_are_valid_and_never_live():
    assert strategies.GOALS
    for g in strategies.GOALS:
        assert g["label"] and g["plain"] and g["honest_note"]
        assert g["patch"]
        for key, value in g["patch"].items():
            ok, why = strategies.validate(key, value)
            assert ok, (g["id"], key, why)
        assert g["patch"].get("trading_enabled", False) is False


def test_config_exposes_goals():
    with TestClient(app) as c:
        d = c.get("/api/config").json()
    assert [g["id"] for g in d["goals"]] == [g["id"] for g in strategies.GOALS]


def test_preview_validates_without_saving(monkeypatch):
    from live import benchmark
    captured = {}

    def fake(patch, window="all"):
        captured.update(patch=patch, window=window)
        return {"ok": True, "arms": [], "preview": {"unsaved": True}}

    monkeypatch.setattr(benchmark, "preview_settings", fake)
    before = strategies.load_settings()
    with TestClient(app) as c:
        bad = c.post("/api/config/preview", json={"patch": {"quantile": 9}})
        assert bad.status_code == 422
        good = c.post("/api/config/preview", json={
            "patch": {"rebalance_sessions": 40, "sleeve": 0.25},
            "window": "all",
        })
    assert good.status_code == 200
    assert good.json()["preview"]["unsaved"] is True
    assert captured["patch"]["sleeve"] == 0.25
    assert strategies.load_settings() == before
