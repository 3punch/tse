"""Single-user product login (opt-in, no DB)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, auth


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "USERNAME", "karbar")
    monkeypatch.setattr(auth, "PASSWORD", "secret12345678")
    monkeypatch.setattr(auth, "_SECRET", b"test-secret")
    return TestClient(api.app)


def test_auth_disabled_by_default():
    client = TestClient(api.app)
    assert auth.ENABLED is False
    assert client.get("/api/profile").status_code == 200
    assert client.get("/api/auth/status").json()["enabled"] is False


def test_login_page_and_guard(auth_on):
    assert auth_on.get("/login").status_code == 200
    assert auth_on.get("/api/profile").status_code == 401
    assert auth_on.get("/", follow_redirects=False).status_code == 303
    assert auth_on.get("/static/app.js").status_code == 200


def test_login_logout_and_tamper(auth_on):
    bad = auth_on.post("/api/auth/login", json={"username": "karbar", "password": "nope"})
    assert bad.status_code == 401

    ok = auth_on.post("/api/auth/login",
                      json={"username": "karbar", "password": "secret12345678"})
    assert ok.status_code == 200
    assert auth.COOKIE in ok.cookies
    auth_on.cookies.update(ok.cookies)
    assert auth_on.get("/api/profile").status_code == 200
    assert auth_on.get("/api/auth/status").json()["authenticated"] is True

    token = ok.cookies[auth.COOKIE]
    assert auth.valid_token(token[:-1] + ("a" if token[-1] != "a" else "b")) is False

    auth_on.post("/api/auth/logout")
    assert auth_on.get("/api/profile").status_code == 401
