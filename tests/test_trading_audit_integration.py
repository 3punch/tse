"""A1 — trading-state audit integration, isolated from production state.

Every test redirects both the settings file and ``TSE_AUDIT_PATH`` under
``tmp_path``. The global safety guard from ``conftest.py`` remains active, so
neither the real settings file nor either paper-trading database can be
written. Audit failures and settings failures are injected with monkeypatch.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from live import api, audit, strategies

PHRASE = strategies.TRADING_CONFIRM_PHRASE
# Captured before any fixture monkeypatch: the real production path.
REAL_SETTINGS_PATH = strategies.SETTINGS_PATH


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = tmp_path / "user_settings.json"
    audit_file = tmp_path / "audit" / "config_audit.jsonl"
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings)
    monkeypatch.setenv(audit.ENV_PATH, str(audit_file))
    settings.write_text(json.dumps({"trading_enabled": False}), encoding="utf-8")
    return SimpleNamespace(client=TestClient(api.app), settings=settings,
                           audit_file=audit_file, tmp_path=tmp_path)


def seed(env, enabled: bool) -> None:
    env.settings.write_text(json.dumps({"trading_enabled": enabled}),
                            encoding="utf-8")


def events(env) -> list[dict]:
    if not env.audit_file.exists():
        return []
    return [json.loads(line) for line in
            env.audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]


def of(env, event_type: str) -> list[dict]:
    return [e for e in events(env) if e["event_type"] == event_type]


def persisted(env) -> bool:
    return json.loads(env.settings.read_text(encoding="utf-8"))["trading_enabled"]


# ---------------------------------------------------------------------------
# Enable — fail closed
# ---------------------------------------------------------------------------
def test_valid_enable_records_attempt_then_success(env):
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "trading_enabled": True,
                        "previous": False, "changed": True}
    assert persisted(env) is True
    attempts = [e for e in of(env, "trading.enabled") if e["result"] == "observed"]
    terminal = [e for e in of(env, "trading.enabled") if e["result"] == "success"]
    assert len(attempts) == 1 and len(terminal) == 1
    assert attempts[0]["seq"] < terminal[0]["seq"]
    assert attempts[0]["previous_value"] is False
    assert terminal[0]["previous_value"] is False
    assert terminal[0]["new_value"] is True
    assert audit.verify(env.audit_file).valid is True


def test_missing_confirmation_is_rejected_and_recorded(env):
    r = env.client.put("/api/config/trading", json={"enabled": True})
    assert r.status_code == 422
    assert persisted(env) is False
    denied = of(env, "trading.rejected")
    assert len(denied) == 1
    assert denied[0]["reason"] == "confirmation mismatch"
    assert denied[0]["metadata"]["failure_category"] == "confirmation_mismatch"
    assert "PAPER TRADING" not in env.audit_file.read_text(encoding="utf-8")


def test_wrong_confirmation_is_rejected_and_recorded(env):
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE.lower()})
    assert r.status_code == 422
    assert persisted(env) is False
    assert of(env, "trading.rejected")[0]["result"] == "rejected"


def test_audit_failure_blocks_enable(env, monkeypatch):
    def broken(_event, _path=None):
        raise audit.AuditError("sink down")

    monkeypatch.setattr(audit, "append_event", broken)
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 503
    assert r.json()["trading_enabled"] is False
    assert persisted(env) is False
    assert not env.audit_file.exists()


def test_settings_failure_after_audit_does_not_report_success(env, monkeypatch):
    def broken(_enabled):
        raise OSError("disk full")

    monkeypatch.setattr(strategies, "set_trading_enabled", broken)
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 500
    assert persisted(env) is False
    failed = [e for e in of(env, "trading.enabled") if e["result"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["metadata"]["failure_category"] == "settings_persistence"
    assert of(env, "trading.enabled")[0]["result"] == "observed"
    assert audit.verify(env.audit_file).valid is True


def test_terminal_audit_failure_rolls_back_to_disabled(env, monkeypatch):
    real = audit.append_event
    calls = []

    def flaky(event, path=None):
        calls.append(event)
        if len(calls) == 2:
            raise OSError("sink down")
        return real(event, path)

    monkeypatch.setattr(audit, "append_event", flaky)
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 503
    assert r.json()["ok"] is False
    assert r.json()["trading_enabled"] is False
    assert persisted(env) is False
    assert of(env, "trading.rejected")[0]["result"] == "fail_closed"
    assert not any(e["result"] == "success" for e in of(env, "trading.enabled"))


def _terminal_failure_with_followup(env, monkeypatch, followup_payload,
                                    inspect=None):
    """Hold the first enable at its failing terminal audit event.

    A follow-up request is started from another thread while the first request
    still owns the settings lock, then held at a gate. The probe records
    whether that follow-up finished early; it must not, or a later rollback
    could overwrite a newer state transition. `inspect` runs after rollback but
    before the follow-up is released, so the test can observe the exact state
    the failed request reported.
    """
    real = audit.append_event
    worker = {}
    probe = {"started": False, "completed_early": False}
    triggered = []

    def followup():
        probe_started.set()
        release.wait(1)
        replies["followup"] = env.client.put("/api/config/trading",
                                             json=followup_payload)
        done.set()

    def flaky(event, path=None):
        if (not triggered
                and event.get("event_type") == "trading.enabled"
                and event.get("result") == "success"):
            triggered.append(True)
            thread = threading.Thread(target=followup, daemon=True)
            worker["thread"] = thread
            thread.start()
            probe["started"] = probe_started.wait(1)
            probe["completed_early"] = done.wait(0.1)
            raise OSError("sink down")
        return real(event, path)

    probe_started = threading.Event()
    replies = {}
    done = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(audit, "append_event", flaky)
    first = env.client.put("/api/config/trading",
                           json={"enabled": True, "confirm": PHRASE})
    assert probe["started"] is True
    assert probe["completed_early"] is False
    if inspect is not None:
        inspect(first)
    release.set()
    assert done.wait(1) is True
    worker["thread"].join(timeout=1)
    return first, replies["followup"]


def test_terminal_failure_blocks_concurrent_disable(env, monkeypatch):
    def inspect(first):
        assert first.status_code == 503
        assert first.json()["trading_enabled"] is False
        assert persisted(env) is False

    first, followup = _terminal_failure_with_followup(
        env, monkeypatch, {"enabled": False}, inspect=inspect)

    assert followup.status_code == 200
    assert followup.json()["changed"] is False
    assert followup.json()["trading_enabled"] is False

    first_id = first.json()["request_id"]
    assert not any(e.get("request_id") == first_id
                   and e.get("result") == "success" for e in events(env))
    rejected = of(env, "trading.rejected")
    assert len(rejected) == 1
    assert rejected[0]["result"] == "fail_closed"
    assert rejected[0]["new_value"] is False
    assert not any(e["result"] == "success" for e in of(env, "trading.enabled"))
    assert not any(e["result"] == "success" for e in of(env, "trading.disabled"))
    assert audit.verify(env.audit_file).valid is True


def test_terminal_failure_blocks_concurrent_enable(env, monkeypatch):
    def inspect(first):
        assert first.status_code == 503
        assert first.json()["trading_enabled"] is False
        assert persisted(env) is False

    first, followup = _terminal_failure_with_followup(
        env, monkeypatch, {"enabled": True, "confirm": PHRASE}, inspect=inspect)

    assert followup.status_code == 200
    assert followup.json()["changed"] is True
    assert followup.json()["trading_enabled"] is True
    assert persisted(env) is True

    first_id = first.json()["request_id"]
    assert not any(e.get("request_id") == first_id
                   and e.get("result") == "success" for e in events(env))
    successes = [e for e in of(env, "trading.enabled")
                 if e["result"] == "success"]
    assert len(successes) == 1
    assert successes[0]["request_id"] != first_id
    assert successes[0]["new_value"] is True
    assert audit.verify(env.audit_file).valid is True


def test_repeated_enable_is_idempotent(env):
    seed(env, True)
    r = env.client.put("/api/config/trading",
                       json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 200
    assert r.json()["changed"] is False
    assert len(of(env, "trading.noop")) == 1
    assert not any(e["result"] == "success" for e in of(env, "trading.enabled"))


def test_enable_never_logs_confirmation_phrase(env):
    env.client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE})
    assert PHRASE not in env.audit_file.read_text(encoding="utf-8")


def test_malformed_json_is_rejected_safely(env):
    r = env.client.put("/api/config/trading",
                       content=b'{"enabled":',
                       headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert persisted(env) is False
    assert events(env) == []


# ---------------------------------------------------------------------------
# Disable — fail open for safety
# ---------------------------------------------------------------------------
def test_valid_disable_succeeds(env):
    seed(env, True)
    r = env.client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "trading_enabled": False,
                        "previous": True, "changed": True}
    assert persisted(env) is False
    terminal = [e for e in of(env, "trading.disabled") if e["result"] == "success"]
    assert len(terminal) == 1
    assert terminal[0]["previous_value"] is True
    assert terminal[0]["new_value"] is False


def test_disable_succeeds_when_audit_is_unavailable(env, monkeypatch):
    seed(env, True)

    def broken(_event, _path=None):
        raise audit.AuditError("sink down")

    monkeypatch.setattr(audit, "append_event", broken)
    r = env.client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["trading_enabled"] is False
    assert persisted(env) is False


def test_audit_failure_returns_warning_not_false_disable(env, monkeypatch):
    seed(env, True)
    def broken(_event, _path=None):
        raise OSError("full")

    monkeypatch.setattr(audit, "append_event", broken)
    r = env.client.put("/api/config/trading", json={"enabled": False})
    body = r.json()
    assert body["ok"] is True and body["changed"] is True
    assert "audit_warning" in body
    assert "paths" not in body and "traceback" not in body


def test_settings_failure_does_not_report_disable_success(env, monkeypatch):
    seed(env, True)

    def broken(_enabled):
        raise OSError("disk full")

    monkeypatch.setattr(strategies, "set_trading_enabled", broken)
    r = env.client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 500
    assert r.json()["ok"] is False
    assert persisted(env) is True
    assert of(env, "trading.disabled")[0]["result"] == "failed"


def test_repeated_disable_is_idempotent(env):
    r = env.client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["changed"] is False
    assert len(of(env, "trading.noop")) == 1
    assert of(env, "trading.disabled") == []


# ---------------------------------------------------------------------------
# State correctness
# ---------------------------------------------------------------------------
def test_previous_and_new_values_are_honest(env):
    env.client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE})
    env.client.put("/api/config/trading", json={"enabled": False})
    rows = events(env)
    assert [(e["previous_value"], e["new_value"]) for e in rows] == [
        (False, False), (False, True), (True, False)]
    assert [e["seq"] for e in rows] == list(range(1, len(rows) + 1))


def test_attempt_is_distinct_from_success(env):
    env.client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE})
    results = [e["result"] for e in of(env, "trading.enabled")]
    assert results == ["observed", "success"]


def test_noop_is_not_a_transition(env):
    env.client.put("/api/config/trading", json={"enabled": False})
    noop = of(env, "trading.noop")[0]
    assert noop["result"] == "ignored"
    assert noop["metadata"]["changed"] is False
    assert noop["previous_value"] == noop["new_value"] is False


def test_enable_failure_never_leaves_state_true(env, monkeypatch):
    def broken(_event, _path=None):
        raise audit.AuditError("sink down")

    monkeypatch.setattr(audit, "append_event", broken)
    rejected = env.client.put("/api/config/trading", json={"enabled": True})
    blocked = env.client.put("/api/config/trading",
                             json={"enabled": True, "confirm": PHRASE})
    assert rejected.status_code == 422 and blocked.status_code == 503
    assert persisted(env) is False


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------
def test_concurrent_enable_requests(env):
    def send(_i):
        return env.client.put("/api/config/trading",
                              json={"enabled": True, "confirm": PHRASE})

    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(send, range(6)))
    assert all(r.status_code == 200 for r in replies)
    assert sum(bool(r.json()["changed"]) for r in replies) == 1
    assert persisted(env) is True
    assert len([e for e in of(env, "trading.enabled")
                if e["result"] == "success"]) == 1
    assert audit.verify(env.audit_file).valid is True


def test_concurrent_disable_requests(env):
    seed(env, True)

    def send(_i):
        return env.client.put("/api/config/trading", json={"enabled": False})

    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(send, range(6)))
    assert all(r.status_code == 200 for r in replies)
    assert sum(bool(r.json()["changed"]) for r in replies) == 1
    assert persisted(env) is False
    assert len([e for e in of(env, "trading.disabled")
                if e["result"] == "success"]) == 1


def test_enable_disable_race(env):
    def send(i):
        if i % 2:
            return env.client.put("/api/config/trading",
                                  json={"enabled": True, "confirm": PHRASE})
        return env.client.put("/api/config/trading", json={"enabled": False})

    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(send, range(6)))
    assert all(r.status_code == 200 for r in replies)
    enabled_changes = sum(bool(r.json()["changed"]) for r in replies
                          if r.json()["trading_enabled"] is True)
    disabled_changes = sum(bool(r.json()["changed"]) for r in replies
                           if r.json()["trading_enabled"] is False)
    assert enabled_changes == len([e for e in of(env, "trading.enabled")
                                   if e["result"] == "success"])
    assert disabled_changes == len([e for e in of(env, "trading.disabled")
                                    if e["result"] == "success"])
    assert persisted(env) in (True, False)


def test_event_ordering_and_state_consistency(env):
    env.client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE})
    env.client.put("/api/config/trading", json={"enabled": False})
    rows = events(env)
    assert [e["seq"] for e in rows] == list(range(1, len(rows) + 1))
    stamps = [e["timestamp_utc"] for e in rows]
    assert stamps == sorted(stamps)
    result = audit.verify(env.audit_file)
    assert result.valid is True and result.record_count == len(rows)


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------
def test_tests_use_only_temporary_paths(env):
    assert str(env.tmp_path) in str(env.settings)
    assert str(env.tmp_path) in str(env.audit_file)
    assert env.settings != REAL_SETTINGS_PATH
    assert env.audit_file.parent != audit.DEFAULT_PATH.parent


def test_no_paper_database_writes(env):
    # The guard rejects writes to either paper.db; only the temp audit and
    # settings files may be created by this test module.
    names = {p.name for p in env.tmp_path.rglob("*")}
    assert "paper.db" not in names


def test_a0_verification_remains_valid_after_integration(env):
    env.client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE})
    env.client.put("/api/config/trading", json={"enabled": False})
    result = audit.verify(env.audit_file)
    assert result.valid is True
    assert result.last_seq == len(events(env))
