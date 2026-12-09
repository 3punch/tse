"""A2 — configuration audit integration, isolated under tmp_path.

The global pytest safety guard remains active; neither production settings
nor either paper-trading database can be written by this module.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from live import api, audit, strategies

PHRASE = strategies.TRADING_CONFIRM_PHRASE
REAL_SETTINGS_PATH = strategies.SETTINGS_PATH


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = tmp_path / "user_settings.json"
    audit_file = tmp_path / "audit" / "config_audit.jsonl"
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings)
    monkeypatch.setenv(audit.ENV_PATH, str(audit_file))
    seed = strategies.default_settings()
    seed["trading_enabled"] = False
    with open(settings, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(seed, indent=2, ensure_ascii=False))
    return SimpleNamespace(client=TestClient(api.app), settings=settings,
                           audit_file=audit_file, tmp_path=tmp_path)


def events(env) -> list[dict]:
    if not env.audit_file.exists():
        return []
    return [json.loads(line) for line in
            env.audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]


def of(env, event_type: str) -> list[dict]:
    return [e for e in events(env) if e["event_type"] == event_type]


def persisted(env) -> dict:
    return json.loads(env.settings.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Successful configuration updates
# ---------------------------------------------------------------------------
def test_valid_change_produces_accurate_event(env):
    r = env.client.put("/api/config", json={"quantile": 0.88})
    assert r.status_code == 200
    row = of(env, "config.updated")[0]
    assert row["result"] == "success"
    assert row["endpoint"] == "PUT /api/config"
    assert row["actor"] == audit.local_actor()
    assert row["metadata"]["changed_keys"] == ["quantile"]
    assert row["previous_value"] == {"quantile": 0.9}
    assert row["new_value"] == {"quantile": 0.88}
    assert persisted(env)["quantile"] == 0.88


def test_multiple_changed_settings_are_recorded(env):
    env.client.put("/api/config", json={"quantile": 0.88, "sleeve": 0.5})
    row = of(env, "config.updated")[0]
    assert row["metadata"]["changed_keys"] == ["quantile", "sleeve"]
    assert row["new_value"] == {"quantile": 0.88, "sleeve": 0.5}


def test_noop_produces_no_false_update_event(env):
    before = env.settings.read_bytes()
    r = env.client.put("/api/config", json={"quantile": 0.9})
    assert r.status_code == 200
    assert events(env) == []
    assert env.settings.read_bytes() == before


def test_chain_valid_after_successful_operations(env):
    for value in (0.88, 0.87, 0.86):
        env.client.put("/api/config", json={"quantile": value})
    assert audit.verify(env.audit_file).valid is True


# ---------------------------------------------------------------------------
# Rejections and failures
# ---------------------------------------------------------------------------
def test_invalid_configuration_is_rejected_and_audited(env):
    before = env.settings.read_bytes()
    r = env.client.put("/api/config", json={"quantile": 9})
    assert r.status_code == 422
    row = of(env, "config.rejected")[0]
    assert row["result"] == "rejected"
    assert "quantile" in row["reason"]
    assert env.settings.read_bytes() == before


def test_validation_failure_never_persists_partial_patch(env):
    before = env.settings.read_bytes()
    r = env.client.put("/api/config", json={"quantile": 0.88, "sleeve": 9})
    assert r.status_code == 422
    assert persisted(env)["quantile"] == 0.9
    assert env.settings.read_bytes() == before
    assert not of(env, "config.updated")


def test_persistence_failure_has_no_false_success_event(env, monkeypatch):
    def broken(_patch):
        raise OSError("disk full")

    monkeypatch.setattr(strategies, "apply_settings_patch", broken)
    before = env.settings.read_bytes()
    r = env.client.put("/api/config", json={"quantile": 0.88})
    assert r.status_code == 500
    assert r.json()["ok"] is False
    assert env.settings.read_bytes() == before
    assert not of(env, "config.updated")
    assert of(env, "config.write_failed")[0]["result"] == "failed"


def test_audit_append_failure_keeps_truthful_response(env, monkeypatch):
    def broken(_event, _path=None):
        raise audit.AuditError("sink down")

    monkeypatch.setattr(audit, "append_event", broken)
    r = env.client.put("/api/config", json={"quantile": 0.88})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert "audit_warning" in r.json()
    assert persisted(env)["quantile"] == 0.88
    assert events(env) == []


def test_rejected_request_stays_rejected_when_audit_fails(env, monkeypatch):
    def broken(_event, _path=None):
        raise audit.AuditError("sink down")

    monkeypatch.setattr(audit, "append_event", broken)
    before = env.settings.read_bytes()
    r = env.client.put("/api/config", json={"quantile": 9})
    assert r.status_code == 422
    assert env.settings.read_bytes() == before
    assert "audit_warning" in r.json()


# ---------------------------------------------------------------------------
# Legacy trading field
# ---------------------------------------------------------------------------
def test_legacy_same_value_is_ignored_and_audited(env):
    r = env.client.put("/api/config",
                       json={"trading_enabled": False, "quantile": 0.88})
    assert r.status_code == 200
    assert r.json()["ignored"] == [strategies.TRADING_KEY]
    row = of(env, "config.legacy_ignored")[0]
    assert row["result"] == "ignored"
    assert persisted(env)["trading_enabled"] is False
    # The quantile really changed, so an ordinary update event is expected;
    # the legacy field itself only produced the ignored event.
    assert of(env, "config.updated")[0]["new_value"] == {"quantile": 0.88}


def test_legacy_different_value_is_rejected_and_audited(env):
    before = env.settings.read_bytes()
    r = env.client.put("/api/config",
                       json={"trading_enabled": True, "quantile": 0.88})
    assert r.status_code == 422
    assert of(env, "config.legacy_rejected")[0]["result"] == "rejected"
    assert env.settings.read_bytes() == before
    assert persisted(env)["trading_enabled"] is False


def test_legacy_requests_never_change_trading_state(env):
    env.client.put("/api/config", json={"trading_enabled": True})
    env.client.put("/api/config", json={"trading_enabled": False, "sleeve": 0.5})
    assert persisted(env)["trading_enabled"] is False
    assert not any(e["event_type"] in ("trading.enabled", "trading.disabled")
                   for e in events(env))


# ---------------------------------------------------------------------------
# Privacy and concurrency
# ---------------------------------------------------------------------------
def test_secret_like_keys_are_not_recorded(env):
    r = env.client.put("/api/config", json={"password": "hunter2"})
    assert r.status_code == 422
    text = env.audit_file.read_text(encoding="utf-8")
    assert "hunter2" not in text
    assert "password" not in text
    assert of(env, "config.rejected")[0]["reason"] == "invalid field"


def test_confirmation_phrase_is_never_recorded(env):
    env.client.put("/api/config/trading", json={"enabled": True, "confirm": PHRASE})
    env.client.put("/api/config", json={"quantile": 0.88})
    assert PHRASE not in env.audit_file.read_text(encoding="utf-8")


def test_concurrent_updates_do_not_produce_false_changes(env):
    def send(_i):
        return env.client.put("/api/config", json={"quantile": 0.88})

    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(send, range(6)))
    assert all(r.status_code == 200 for r in replies)
    assert persisted(env)["quantile"] == 0.88
    assert len([e for e in of(env, "config.updated")
                if e["result"] == "success"]) <= 1
    assert audit.verify(env.audit_file).valid is True


def test_tests_use_temporary_paths(env):
    assert env.settings != REAL_SETTINGS_PATH
    assert env.audit_file.parent != audit.DEFAULT_PATH.parent
