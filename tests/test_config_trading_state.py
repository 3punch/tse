"""Trading-state isolation (Phase 2D-3E).

`trading_enabled` is no longer an ordinary tunable: an ordinary settings save
must never move it, and the dedicated endpoint must require an explicit
confirmation to enable it.

Every test writes to a temporary settings file. The global safety guard in
conftest.py refuses the real `configs/user_settings.json` and the runtime
`runtime_config/user_settings.json`, so a mistake here cannot reach production.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from live import audit, strategies

TRADING = strategies.TRADING_KEY
PHRASE = strategies.TRADING_CONFIRM_PHRASE
APP_JS = Path(__file__).resolve().parent.parent / "live" / "static" / "app.js"


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    p = tmp_path / "user_settings.json"
    monkeypatch.setattr(strategies, "SETTINGS_PATH", p)
    # A1 emits audit events from this endpoint; keep them under tmp_path so
    # the production reports/ directory is never touched by these tests.
    monkeypatch.setenv(audit.ENV_PATH, str(tmp_path / "config_audit.jsonl"))
    return p


@pytest.fixture
def client(settings_path):
    from fastapi.testclient import TestClient

    from live.api import app

    yield TestClient(app)          # no `with`: the real lifespan must not run


def _seed(path: Path, **overrides) -> dict:
    data = {"scorer": "momentum", "quantile": 0.90, "sleeve": 0.30,
            "rebalance_sessions": 10, "trading_enabled": False}
    data.update(overrides)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


# ---------------------------------------------------------------------------
# Ordinary configuration cannot move trading state
# ---------------------------------------------------------------------------
def test_normal_save_cannot_enable_trading(settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    settings, errors, ignored = strategies.apply_settings_patch({"trading_enabled": True})
    assert errors and "PUT /api/config/trading" in errors[0]
    assert ignored == []
    assert settings[TRADING] is False
    assert settings_path.read_bytes() == before


def test_normal_save_cannot_disable_trading(settings_path):
    _seed(settings_path, trading_enabled=True)
    before = settings_path.read_bytes()
    _settings, errors, _ignored = strategies.apply_settings_patch({"trading_enabled": False})
    assert errors
    assert strategies.trading_enabled() is True
    assert settings_path.read_bytes() == before


def test_save_without_trading_key_preserves_state(settings_path):
    _seed(settings_path, trading_enabled=True)
    settings, errors, ignored = strategies.apply_settings_patch({"quantile": 0.88})
    assert errors == [] and ignored == []
    assert settings[TRADING] is True
    assert strategies.load_settings()["quantile"] == 0.88
    assert json.loads(settings_path.read_text(encoding="utf-8"))[TRADING] is True


def test_legacy_same_value_is_tolerated_and_ignored(settings_path):
    _seed(settings_path)
    settings, errors, ignored = strategies.apply_settings_patch(
        {"trading_enabled": False, "sleeve": 0.40})
    assert errors == []
    assert ignored == [TRADING]
    assert settings["sleeve"] == 0.40
    assert strategies.trading_enabled() is False


def test_invalid_payload_writes_nothing(settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    _settings, errors, _ignored = strategies.apply_settings_patch({"quantile": 9})
    assert errors
    assert settings_path.read_bytes() == before


def test_validation_is_all_or_nothing(settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    _settings, errors, _ignored = strategies.apply_settings_patch(
        {"quantile": 0.88, "sleeve": 99})
    assert len(errors) == 1
    assert settings_path.read_bytes() == before
    assert strategies.load_settings()["quantile"] == 0.90


def test_unrelated_settings_survive_a_save(settings_path):
    seeded = _seed(settings_path)
    strategies.apply_settings_patch({"quantile": 0.85})
    after = json.loads(settings_path.read_text(encoding="utf-8"))
    for key, value in seeded.items():
        if key == "quantile":
            continue
        assert after[key] == value, key
    assert after["quantile"] == 0.85


def test_trading_is_no_longer_a_tunable():
    assert TRADING not in strategies.TUNABLES
    assert TRADING in strategies.default_settings()


# ---------------------------------------------------------------------------
# Dedicated endpoint
# ---------------------------------------------------------------------------
def test_enable_without_phrase_is_rejected(client, settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    r = client.put("/api/config/trading", json={"enabled": True})
    assert r.status_code == 422
    assert "confirm" in r.json()["errors"][0]
    assert settings_path.read_bytes() == before


def test_wrong_phrase_is_rejected(client, settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    r = client.put("/api/config/trading",
                   json={"enabled": True, "confirm": PHRASE.lower()})
    assert r.status_code == 422
    assert settings_path.read_bytes() == before


def test_exact_phrase_enables(client, settings_path):
    _seed(settings_path)
    r = client.put("/api/config/trading", json={"enabled": True, "confirm": PHRASE})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "trading_enabled": True,
                        "previous": False, "changed": True}
    assert strategies.trading_enabled() is True
    assert json.loads(settings_path.read_text(encoding="utf-8"))[TRADING] is True


def test_disable_needs_no_phrase(client, settings_path):
    _seed(settings_path, trading_enabled=True)
    r = client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["trading_enabled"] is False
    assert r.json()["previous"] is True
    assert strategies.trading_enabled() is False


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None, [], {}])
def test_invalid_enabled_types_are_rejected(client, settings_path, value):
    _seed(settings_path)
    before = settings_path.read_bytes()
    r = client.put("/api/config/trading", json={"enabled": value, "confirm": PHRASE})
    assert r.status_code == 422
    assert settings_path.read_bytes() == before


def test_repeating_state_is_idempotent(client, settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    r = client.put("/api/config/trading", json={"enabled": False})
    assert r.status_code == 200
    assert r.json()["changed"] is False
    assert r.json()["trading_enabled"] is False
    assert settings_path.read_bytes() == before


# ---------------------------------------------------------------------------
# HTTP layer for the ordinary endpoint
# ---------------------------------------------------------------------------
def test_http_ordinary_put_cannot_enable_trading(client, settings_path):
    _seed(settings_path)
    before = settings_path.read_bytes()
    r = client.put("/api/config", json={"trading_enabled": True, "quantile": 0.88})
    assert r.status_code == 422
    assert settings_path.read_bytes() == before


def test_http_ordinary_put_reports_ignored(client, settings_path):
    _seed(settings_path)
    r = client.put("/api/config", json={"trading_enabled": False, "quantile": 0.88})
    assert r.status_code == 200
    assert r.json()["ignored"] == [TRADING]
    assert r.json()["settings"]["quantile"] == 0.88
    assert strategies.trading_enabled() is False


def test_config_get_reports_trading_separately(client, settings_path):
    _seed(settings_path)
    d = client.get("/api/config").json()
    assert d["trading"]["enabled"] is False
    assert d["trading"]["confirmation_phrase"] == PHRASE
    assert TRADING not in d["tunables"]


# ---------------------------------------------------------------------------
# Malformed settings fail closed
# ---------------------------------------------------------------------------
def test_missing_trading_key_defaults_to_false(settings_path):
    settings_path.write_text(json.dumps({"quantile": 0.9}), encoding="utf-8")
    assert strategies.load_settings()[TRADING] is False


def test_malformed_json_cannot_enable_trading(settings_path):
    settings_path.write_text("{not json", encoding="utf-8")
    assert strategies.load_settings()[TRADING] is False


@pytest.mark.parametrize("raw", ['"true"', '"false"', "1", "0", "null", "[]", "{}"])
def test_non_boolean_values_cannot_enable_trading(settings_path, raw):
    settings_path.write_text('{"trading_enabled": ' + raw + "}", encoding="utf-8")
    assert strategies.load_settings()[TRADING] is False


# ---------------------------------------------------------------------------
# Atomic persistence
# ---------------------------------------------------------------------------
def test_atomic_writer_preserves_original_on_failure(settings_path, monkeypatch):
    _seed(settings_path)
    before = settings_path.read_bytes()

    def boom(*_a, **_k):
        raise OSError("injected replace failure")

    monkeypatch.setattr(strategies.os, "replace", boom)
    with pytest.raises(OSError):
        strategies.apply_settings_patch({"quantile": 0.50})
    assert settings_path.read_bytes() == before
    assert [p.name for p in settings_path.parent.iterdir() if p.name.endswith(".tmp")] == []


def test_no_temp_files_remain_after_success(settings_path):
    _seed(settings_path)
    strategies.apply_settings_patch({"quantile": 0.50})
    assert [p.name for p in settings_path.parent.iterdir() if ".tmp" in p.name] == []


def test_concurrent_saves_do_not_lose_updates(settings_path):
    _seed(settings_path)
    failures: list[Exception] = []

    def worker(key, value):
        try:
            for _ in range(25):
                strategies.apply_settings_patch({key: value})
        except Exception as exc:                                  # noqa: BLE001
            failures.append(exc)

    threads = [threading.Thread(target=worker, args=("quantile", 0.80)),
               threading.Thread(target=worker, args=("sleeve", 0.55))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert failures == []
    final = json.loads(settings_path.read_text(encoding="utf-8"))
    assert final["quantile"] == 0.80
    assert final["sleeve"] == 0.55


# ---------------------------------------------------------------------------
# Frontend contract (static source checks; no browser automation)
# ---------------------------------------------------------------------------
def _js() -> str:
    return APP_JS.read_text(encoding="utf-8")


def test_simple_frontend_has_no_trading_controls():
    """The dashboard may read the mode badge, but cannot change trading state.

    The backend setter and its strict confirmation remain covered above; the
    simplified UI intentionally exposes no control or setter call.
    """
    src = _js()
    html = (APP_JS.parent / "index.html").read_text(encoding="utf-8")
    for token in ("/api/config/trading", "toggleTrading",
                  "setTrading(", "window.prompt(", "saveSettings("):
        assert token not in src
    assert "trading-toggle" not in html
    assert TRADING in src          # read-only status badge only


# ---------------------------------------------------------------------------
# Phase 2D-3K — strict setter and truthful health
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["false", "true", 1, 0, None, [], {}])
def test_setter_rejects_non_boolean_without_changing_state(settings_path, bad):
    _seed(settings_path, trading_enabled=False)
    before = settings_path.read_bytes()
    with pytest.raises(TypeError):
        strategies.set_trading_enabled(bad)
    assert settings_path.read_bytes() == before
    assert strategies.trading_enabled() is False


def test_health_reports_persisted_disabled_state(client, settings_path):
    _seed(settings_path, trading_enabled=False)
    assert client.get("/api/health").json() == {
        "ok": True, "service": "web", "trading_enabled": False}


def test_health_reports_persisted_enabled_state(client, settings_path):
    _seed(settings_path, trading_enabled=True)
    body = client.get("/api/health").json()
    assert body["trading_enabled"] is True
    assert body["ok"] is True and body["service"] == "web"


def test_health_survives_settings_read_failure(client, settings_path, monkeypatch):
    _seed(settings_path, trading_enabled=False)
    before = settings_path.read_bytes()

    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr(strategies, "trading_enabled", broken)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["trading_enabled"] is False
    assert settings_path.read_bytes() == before
