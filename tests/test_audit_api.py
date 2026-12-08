"""A2 read-only audit API tests. Audit storage is always redirected to tmp_path."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from live import api, audit, strategies

REAL_SETTINGS_PATH = strategies.SETTINGS_PATH


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "audit" / "config_audit.jsonl"
    settings = tmp_path / "user_settings.json"
    monkeypatch.setenv(audit.ENV_PATH, str(path))
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings)
    settings.write_text(json.dumps({"trading_enabled": False}), encoding="utf-8")
    return SimpleNamespace(path=path, settings=settings, client=TestClient(api.app))


def add(env, event_type="config.updated", result="success", **extra):
    event = {
        "event_type": event_type, "actor": audit.local_actor(), "source": "api",
        "action": "save", "target": "user_settings", "result": result,
        "severity": "info", "metadata": {},
    }
    event.update(extra)
    return audit.append_event(event, env.path)


def write_records(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(audit.canonical_bytes(r) + b"\n" for r in records))


def get(env, query=""):
    return env.client.get("/api/audit/config" + query)


# ---------------------------------------------------------------------------
# Basic reads and filtering
# ---------------------------------------------------------------------------
def test_empty_audit_file(env):
    r = get(env)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["events"] == [] and body["total"] == 0
    assert body["limit"] == 50 and body["offset"] == 0
    assert body["audit_integrity"]["valid"] is True
    assert not env.path.exists()


def test_valid_configuration_events_are_exposed(env):
    add(env, reason="quantile changed")
    add(env, "config.rejected", result="rejected", reason="bad value")
    body = get(env).json()
    assert body["total"] == 2
    assert [e["event_type"] for e in body["events"]] == [
        "config.rejected", "config.updated"]
    assert all(e["event_id"] for e in body["events"])
    assert all("metadata" not in e for e in body["events"])


def test_trading_events_are_excluded(env):
    add(env, "trading.enabled", result="success")
    add(env, "trading.disabled", result="success")
    add(env, "config.updated")
    body = get(env).json()
    assert body["total"] == 1
    assert body["events"][0]["event_type"] == "config.updated"


def test_newest_first_ordering(env):
    ids = [add(env, target=f"k{i}")["event_id"] for i in range(4)]
    assert [e["event_id"] for e in get(env).json()["events"]] == list(reversed(ids))


# ---------------------------------------------------------------------------
# Bounded pagination
# ---------------------------------------------------------------------------
def test_default_pagination(env):
    for _ in range(60):
        add(env)
    body = get(env).json()
    assert body["limit"] == 50 and len(body["events"]) == 50
    assert body["total"] == 60


def test_maximum_pagination_limit(env):
    for _ in range(210):
        add(env)
    body = get(env, "?limit=1000").json()
    assert body["limit"] == 200 and len(body["events"]) == 200


def test_offset_pagination(env):
    ids = [add(env, target=f"k{i}")["event_id"] for i in range(5)]
    body = get(env, "?limit=2&offset=1").json()
    assert body["offset"] == 1
    assert [e["event_id"] for e in body["events"]] == [ids[3], ids[2]]


def test_malformed_limit_and_offset_normalise(env):
    body = get(env, "?limit=abc&offset=xyz").json()
    assert body["limit"] == 50 and body["offset"] == 0


def test_negative_values_are_normalised(env):
    body = get(env, "?limit=-5&offset=-3").json()
    assert body["limit"] == 1 and body["offset"] == 0


def test_extremely_large_integers_are_clamped(env):
    huge = "9" * 40
    body = get(env, f"?limit={huge}&offset={huge}").json()
    assert body["limit"] == 200 and body["offset"] == 10_000


# ---------------------------------------------------------------------------
# Integrity and corruption
# ---------------------------------------------------------------------------
def test_invalid_hash_chain_is_reported_truthfully(env):
    record = add(env)
    record["entry_hash"] = "0" * 64
    write_records(env.path, [record])
    body = get(env).json()
    assert body["audit_integrity"]["valid"] is False
    assert body["events"] == []
    assert "entry_hash" in json.dumps(body["audit_integrity"])


def test_malformed_jsonl_entry_is_not_exposed(env):
    add(env)
    with open(env.path, "ab") as fh:
        fh.write(b"this is not json\n")
    body = get(env).json()
    assert body["audit_integrity"]["valid"] is False
    assert body["events"] == []
    assert "this is not json" not in json.dumps(body)


def test_schema_invalid_event_is_skipped(env):
    add(env)
    bad = {"event_type": "config.updated", "result": "success"}
    with open(env.path, "ab") as fh:
        fh.write(audit.canonical_bytes(bad) + b"\n")
    body = get(env).json()
    assert body["audit_integrity"]["valid"] is False
    assert body["events"] == []


def test_missing_audit_file(env):
    assert get(env).json()["audit_integrity"]["valid"] is True
    assert not env.path.exists()


def test_partial_final_record_is_reported(env):
    add(env)
    with open(env.path, "ab") as fh:
        fh.write(b'{"event_id":"cut"')
    body = get(env).json()
    assert body["audit_integrity"]["partial_tail"] is True
    assert body["audit_integrity"]["valid"] is False
    assert body["events"] == []


# ---------------------------------------------------------------------------
# Read-only and privacy
# ---------------------------------------------------------------------------
def test_get_never_modifies_audit_file(env):
    add(env)
    add(env, "config.rejected", result="rejected")
    before = env.path.read_bytes()
    get(env)
    get(env, "?limit=1&offset=1")
    assert env.path.read_bytes() == before


def test_get_cannot_mutate_settings(env):
    original = env.settings.read_bytes()
    get(env)
    get(env, "?limit=200")
    assert env.settings.read_bytes() == original


def test_no_paths_or_secrets_leak(env):
    add(env, reason=r"C:\Users\secret token abc1234567890xyz was rejected")
    body = get(env).json()
    text = json.dumps(body)
    assert "C:\\" not in text
    assert "abc1234567890xyz" not in text
    assert str(audit.DEFAULT_PATH) not in text


def test_pagination_boundaries_are_consistent(env):
    for _ in range(5):
        add(env)
    body = get(env, "?limit=200&offset=10000").json()
    assert body["limit"] == 200 and body["offset"] == 10_000
    assert body["events"] == [] and body["total"] == 5
    beyond = get(env, "?offset=99999999999999999999").json()
    assert beyond["offset"] == 10_000 and beyond["total"] == 5


@pytest.mark.parametrize("field", ["event_type", "result", "severity", "source"])
@pytest.mark.parametrize("bad", [[], {}, 7, None])
def test_non_string_enum_fields_do_not_crash_api(env, field, bad):
    add(env)
    record = json.loads(env.path.read_text(encoding="utf-8").splitlines()[0])
    record[field] = bad
    env.path.write_bytes(audit.canonical_bytes(record) + b"\n")
    result = env.client.get("/api/audit/config")
    assert result.status_code == 200
    body = result.json()
    assert body["audit_integrity"]["valid"] is False
    assert body["events"] == []
    assert audit.verify(env.path).valid is False


def test_trading_path_is_never_client_controlled(env):
    add(env)
    r = env.client.get("/api/audit/config", params={"path": str(env.path)})
    assert r.status_code == 200
    assert r.json()["total"] == 1
    assert str(env.path) not in json.dumps(r.json())


def test_api_is_read_only(env):
    methods = [env.client.delete("/api/audit/config"),
               env.client.post("/api/audit/config", json={}),
               env.client.put("/api/audit/config", json={})]
    assert all(r.status_code in (404, 405) for r in methods)
    assert not env.path.exists()
