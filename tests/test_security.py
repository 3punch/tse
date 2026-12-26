"""Security tests: auth fail-closed config, rate limits, token revocation, headers, and research gating."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from live import api, auth, db, user_store


@pytest.fixture(autouse=True)
def _clean_auth_state():
    auth.reset_rate_limits()
    yield
    auth.reset_rate_limits()


def test_validate_runtime_config_rejects_default_or_empty_password(monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", False)

    for bad in ("", "bourse1405", "CHANGE_THIS_PASSWORD", "12345", "ElevenChars"):
        monkeypatch.setattr(auth, "PASSWORD", bad)
        with pytest.raises(RuntimeError, match="TSE_WEB_PASSWORD"):
            auth.validate_runtime_config()
        assert auth.check_credentials("karbar", bad) is False

    monkeypatch.setattr(auth, "PASSWORD", "Str0ngPass!99")
    auth.validate_runtime_config()
    assert auth.check_credentials("karbar", "Str0ngPass!99") is True


def test_multi_user_does_not_auto_enable_register_or_local_admin(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", False)
    monkeypatch.setattr(auth, "ALLOW_LOCAL_ADMIN", False)
    monkeypatch.setattr(auth, "USERNAME", "karbar")
    monkeypatch.setattr(auth, "PASSWORD", "Str0ngPass!99")
    monkeypatch.setattr(auth, "_SECRET", b"sec-test-secret")

    client = TestClient(api.app)
    assert client.get("/api/auth/status").json()["allow_register"] is False
    assert client.post("/api/auth/register",
                       json={"username": "bob", "password": "secret12345678"}).status_code == 403
    # Local .env admin fallback is disabled in multi-user mode unless explicitly enabled
    assert client.post("/api/auth/login",
                       json={"username": "karbar", "password": "Str0ngPass!99"}).status_code == 401


def test_logout_and_password_change_revoke_previous_tokens(tmp_path, monkeypatch):
    udb = tmp_path / "users.db"
    monkeypatch.setattr(user_store, "USERS_DB_PATH", udb)
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", True)
    monkeypatch.setattr(auth, "_SECRET", b"revocation-test-secret")

    c1 = TestClient(api.app)
    r = c1.post("/api/auth/register", json={"username": "alice", "password": "oldpassword1"})
    assert r.status_code == 200
    old_token = r.cookies[auth.COOKIE]
    c1.cookies.update(r.cookies)
    assert c1.get("/api/profile").status_code == 200

    # Logout revokes that exact token even if someone replays the cookie
    c1.post("/api/auth/logout")
    assert auth.valid_token(old_token) is False
    c_replay = TestClient(api.app)
    c_replay.cookies.set(auth.COOKIE, old_token)
    assert c_replay.get("/api/profile").status_code == 401

    # Two concurrent sessions; changing password revokes BOTH old sessions
    c2 = TestClient(api.app)
    c3 = TestClient(api.app)
    l2 = c2.post("/api/auth/login", json={"username": "alice", "password": "oldpassword1"})
    l3 = c3.post("/api/auth/login", json={"username": "alice", "password": "oldpassword1"})
    assert l2.status_code == 200 and l3.status_code == 200
    c2.cookies.update(l2.cookies)
    c3.cookies.update(l3.cookies)

    cp = c2.post("/api/auth/password", json={
        "current_password": "oldpassword1",
        "new_password": "newpassword2",
    })
    assert cp.status_code == 200
    c2.cookies.update(cp.cookies)
    assert c2.get("/api/profile").status_code == 200
    # Other device's older session_version token is now rejected
    assert c3.get("/api/profile").status_code == 401


def test_login_rate_limiting(monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", False)
    monkeypatch.setattr(auth, "USERNAME", "karbar")
    monkeypatch.setattr(auth, "PASSWORD", "Str0ngPass!99")
    monkeypatch.setattr(auth, "_SECRET", b"rate-limit-secret")

    client = TestClient(api.app)
    for _ in range(10):
        res = client.post("/api/auth/login", json={"username": "karbar", "password": "wrong"})
        assert res.status_code == 401

    blocked = client.post("/api/auth/login",
                          json={"username": "karbar", "password": "Str0ngPass!99"})
    assert blocked.status_code == 429


def test_security_headers_and_https_cookie_flag(monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", False)
    monkeypatch.setattr(auth, "USERNAME", "karbar")
    monkeypatch.setattr(auth, "PASSWORD", "Str0ngPass!99")
    monkeypatch.setattr(auth, "_SECRET", b"headers-secret")

    client = TestClient(api.app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "SAMEORIGIN"
    assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "default-src 'self'" in resp.headers.get("content-security-policy", "")

    # Plain HTTP does not force Secure flag; forwarded HTTPS sets Secure
    r_http = client.post("/api/auth/login",
                         json={"username": "karbar", "password": "Str0ngPass!99"})
    assert r_http.status_code == 200
    assert "secure" not in r_http.headers.get("set-cookie", "").lower()

    r_https = client.post(
        "/api/auth/login",
        json={"username": "karbar", "password": "Str0ngPass!99"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert r_https.status_code == 200
    assert "secure" in r_https.headers.get("set-cookie", "").lower()


def test_compose_and_env_example_have_safe_defaults():
    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    env_ex = (root / ".env.example").read_text(encoding="utf-8")

    assert "bourse1405" not in compose
    assert 'TSE_ENABLE_RESEARCH: "${TSE_ENABLE_RESEARCH:-0}"' in compose
    assert 'TSE_ALLOW_REGISTER: "${TSE_ALLOW_REGISTER:-0}"' in compose
    assert "goatt" not in env_ex
    assert "TSE_ENABLE_RESEARCH=0" in env_ex
    assert "TSE_ALLOW_REGISTER=0" in env_ex


def test_research_disabled_blocks_api_endpoints(monkeypatch):
    monkeypatch.setattr(api, "RESEARCH_ENABLED", False)
    real_connect = db.connect
    monkeypatch.setattr(api.db, "connect", lambda: real_connect(":memory:"))
    client = TestClient(api.app)
    for route in ("/api/benchmark", "/api/sensitivity", "/api/strategies",
                  "/api/forward/status", "/api/trials", "/api/advisor/core"):
        assert client.get(route).status_code == 404, route
