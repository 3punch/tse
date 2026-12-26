"""Tests for گام ۲ multi-user auth, registration, and strict per-user isolation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, auth, user_store


@pytest.fixture
def multi_client(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", True)
    monkeypatch.setattr(auth, "_SECRET", b"multi-user-test-secret")
    return lambda: TestClient(api.app)


def test_registration_validation_and_duplicate_rejection(multi_client):
    c = multi_client()
    assert c.get("/api/auth/status").json()["allow_register"] is True

    # Invalid username
    r_bad_u = c.post("/api/auth/register", json={"username": "a!", "password": "password123456"})
    assert r_bad_u.status_code == 422

    # Short password
    r_bad_p = c.post("/api/auth/register", json={"username": "alice", "password": "123"})
    assert r_bad_p.status_code == 422

    # Success
    r_ok = c.post("/api/auth/register", json={"username": "Alice", "password": "secret12345678"})
    assert r_ok.status_code == 200
    assert r_ok.json()["username"] == "alice"
    assert auth.COOKIE in r_ok.cookies

    # Duplicate rejected
    c2 = multi_client()
    r_dup = c2.post("/api/auth/register", json={"username": "alice", "password": "other1234567"})
    assert r_dup.status_code == 422

    # Login works with normalized username, fails with wrong password
    assert c2.post("/api/auth/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    r_login = c2.post("/api/auth/login", json={"username": "ALICE", "password": "secret12345678"})
    assert r_login.status_code == 200
    assert r_login.json()["user_id"] == r_ok.json()["user_id"]


def test_register_blocked_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", False)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", False)
    c = TestClient(api.app)
    assert c.post("/api/auth/register", json={"username": "bob", "password": "secret12345678"}).status_code == 403


def test_strict_per_user_isolation_across_journal_notes_studio_and_profile(multi_client):
    alice = multi_client()
    bob = multi_client()

    ra = alice.post("/api/auth/register", json={"username": "alice", "password": "alicepass123"})
    rb = bob.post("/api/auth/register", json={"username": "bob", "password": "bobpass12345"})
    alice.cookies.update(ra.cookies)
    bob.cookies.update(rb.cookies)

    # Alice creates a journal entry, a note, a studio rule, a watchlist, and a profile
    j_add = alice.post("/api/journal", json={
        "symbol": "فولاد",
        "action": "watch",
        "reason": "بررسی شکست مقاومت در الگوی هفتگی",
        "horizon_sessions": 5,
    })
    assert j_add.status_code == 200
    alice_jid = j_add.json()["entry"]["id"]

    n_add = alice.post("/api/notes", json={
        "scope": "symbol", "target": "فولاد", "body": "یادداشت شخصی آلیس", "tags": ["تحلیل"],
    })
    assert n_add.status_code == 200
    alice_nid = n_add.json()["entry"]["id"]

    comp = alice.post("/api/alert-studio/compile", json={
        "text": "اگر قیمت فولاد بالای ۵۰۰۰ رفت خبرم کن", "use_llm": False,
    }).json()["rule"]
    comp.pop("id", None)
    s_add = alice.post("/api/alert-studio/rules", json=comp)
    assert s_add.status_code == 200
    alice_rid = s_add.json()["rule"]["id"]

    assert alice.put("/api/watchlist", json={"symbols": ["فولاد"]}).status_code == 200
    assert alice.put("/api/profile", json={"watchlist": ["فولاد"], "controls": {"goal": "calm"}}).status_code == 200

    # Bob sees ZERO of Alice's records across all surfaces
    assert len(bob.get("/api/journal").json()["items"]) == 0
    assert len(bob.get("/api/notes").json()["items"]) == 0
    assert len(bob.get("/api/alert-studio/rules").json()["rules"]) == 0
    assert bob.get("/api/watchlist?with_rows=false").json()["symbols"] == []
    assert bob.get("/api/profile").json()["watchlist"] == []

    # Bob cannot delete Alice's records
    assert bob.delete(f"/api/journal/{alice_jid}").status_code == 404
    assert bob.delete(f"/api/notes/{alice_nid}").status_code == 404
    assert bob.delete(f"/api/alert-studio/rules/{alice_rid}").status_code == 404

    # Alice still owns all her records
    assert len(alice.get("/api/journal").json()["items"]) == 1
    assert len(alice.get("/api/notes").json()["items"]) == 1
    assert len(alice.get("/api/alert-studio/rules").json()["rules"]) == 1
    assert alice.get("/api/watchlist?with_rows=false").json()["symbols"] == ["فولاد"]
    assert alice.get("/api/profile").json()["controls"]["goal"] == "calm"
