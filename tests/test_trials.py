"""Tests for the append-only research trial registry."""

from __future__ import annotations

import json
import math

import pytest
from fastapi.testclient import TestClient

from live import trials


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    p = tmp_path / "trials" / "trial_registry.jsonl"
    monkeypatch.setattr(trials, "TRIAL_LOG", p)
    return p


def test_record_and_read_trials(log_path):
    a = trials.record_trial(
        "buy/hold band reduces turnover",
        {"keep_top_k": 5, "switch_margin": 0.005},
        {"cagr_vs_gold": -0.12, "trades": 40},
        source="pytest", notes="first")
    b = trials.record_trial(
        "same rule, wider band",
        {"keep_top_k": 8, "switch_margin": 0.01},
        {"cagr_vs_gold": -0.11, "trades": 30},
        source="pytest")
    assert a["trial_no"] == 1 and b["trial_no"] == 2
    assert a["id"] != b["id"]
    assert a["status"] == b["status"] == "research"
    rows = trials.read_trials(10)
    assert [r["id"] for r in rows] == [b["id"], a["id"]]
    assert trials.count_trials() == 2
    assert log_path.read_text(encoding="utf-8").count("\n") == 2


def test_nonfinite_metrics_are_rejected(log_path):
    with pytest.raises(ValueError):
        trials.record_trial("nan", {}, {"x": math.nan})
    assert trials.count_trials() == 0


def test_forged_status_is_ignored(log_path):
    entry = trials.record_trial(
        "cannot promote", {}, {"cagr_vs_gold": 0.9}, source="pytest")
    assert entry["status"] == "research"
    assert trials.read_trials()[0]["status"] == "research"


def test_corrupt_line_does_not_break_read(log_path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("{bad json\n" + json.dumps({
        "id": "ok", "status": "research"}) + "\n", encoding="utf-8")
    rows = trials.read_trials()
    assert len(rows) == 1 and rows[0]["id"] == "ok"


def test_trials_endpoint_is_read_only(log_path, monkeypatch):
    from live.api import app
    trials.record_trial("api view", {"w": "1y"}, {"trades": 4},
                        source="pytest")
    with TestClient(app) as c:
        r = c.get("/api/trials")
        assert r.status_code == 200
        assert r.json()["count"] == 1
        assert r.json()["items"][0]["hypothesis"] == "api view"
        assert c.post("/api/trials", json={}).status_code == 405
