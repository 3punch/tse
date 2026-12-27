"""Settings and jobs shared by all users are for the server's admin only."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, api_news_impact, auth, set_role, user_store

SHARED = {
    ("PUT", "/api/config"), ("PUT", "/api/config/trading"),
    ("POST", "/api/advisor/core/save"), ("POST", "/api/corporate/sync"),
    ("POST", "/api/forward/tick"), ("POST", "/api/history/refresh"),
    ("POST", "/api/cycle"), ("POST", "/api/news/impact-auto"),
}
# Writes that touch only the caller's own data, or nothing at all. A new write
# route must be added here or to SHARED on purpose.
OWN = {
    "/api/auth/", "/api/product/profile", "/api/config/preview",
    "/api/advisor/core/preview", "/api/profile", "/api/scripts", "/api/bale/",
    "/api/telegram/", "/api/watchlist", "/api/alerts/rules",
    "/api/notes", "/api/alert-studio/", "/api/time-machine/",
    "/api/graph/propagate", "/api/codal/detective/analyze",
    "/api/macro/simulate", "/api/copilot/ask", "/api/news/impact-analyze",
    "/api/tts", "/api/news/impacts/feedback", "/api/forecast/",
}


def _writes() -> set[tuple[str, str]]:
    return {(m.upper(), path) for path, ops in api.app.openapi()["paths"].items()
            for m in ops if m.upper() not in ("GET", "HEAD", "OPTIONS")}


@pytest.fixture
def user(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", True)
    monkeypatch.setattr(auth, "_SECRET", b"shared-routes-secret")
    auth._RATE_EVENTS.clear()
    c = TestClient(api.app)
    assert c.post("/api/auth/register", json={
        "username": "ali", "password": "secret12345678"}).status_code == 200
    return c


def test_every_write_route_is_classified():
    unknown = {w for w in _writes() if w not in SHARED
               and not any(w[1].startswith(p) for p in OWN)}
    assert not unknown, f"shared or per-user? {sorted(unknown)}"
    assert SHARED <= _writes()


@pytest.mark.parametrize("method,path", sorted(SHARED))
def test_an_ordinary_user_is_refused(user, method, path):
    # An empty body is enough: the check runs before the handler.
    assert user.request(method, path, json={}).status_code == 403


def _switch(monkeypatch) -> list:
    seen: list = []
    monkeypatch.setattr(api_news_impact.AUTO, "set_enabled",
                        lambda on: seen.append(on) or {"enabled": on})
    return seen


def test_the_admin_role_opens_and_closes_at_once(user, monkeypatch):
    seen = _switch(monkeypatch)
    call = lambda: user.post("/api/news/impact-auto", json={"enabled": False})
    assert user.get("/api/auth/status").json()["is_admin"] is False
    user_store.set_role("ali", "admin")
    assert user.get("/api/auth/status").json()["is_admin"] is True
    assert call().status_code == 200
    user_store.set_role("ali", "user")
    assert call().status_code == 403
    assert seen == [False]


def test_single_user_mode_is_unchanged(monkeypatch):
    seen = _switch(monkeypatch)
    monkeypatch.setattr(auth, "ENABLED", False)
    c = TestClient(api.app)
    assert c.get("/api/auth/status").json()["is_admin"] is True
    assert c.post("/api/news/impact-auto", json={"enabled": True}).status_code == 200
    assert seen == [True]


def test_only_the_admin_may_replace_a_stored_news_analysis(user, monkeypatch):
    forced: list = []
    monkeypatch.setattr(api_news_impact.NI, "analyze_one",
                        lambda **k: forced.append(k["force"]) or {"ok": True})
    body = {"channel": "irna", "message_id": "1", "force": True}
    user.post("/api/news/impact-analyze", json=body)
    user_store.set_role("ali", "admin")
    user.post("/api/news/impact-analyze", json=body)
    assert forced == [False, True]


def test_set_role_refuses_nonsense(user):
    for args in (("ali", "root"), ("nobody", "admin")):
        with pytest.raises(user_store.UserError):
            user_store.set_role(*args)


def test_the_command_line_tool(user, capsys):
    assert set_role.main(["ali", "admin"]) == 0
    assert user.get("/api/auth/status").json()["is_admin"] is True
    assert set_role.main(["nobody", "admin"]) == 1
    assert set_role.main([]) == 2
