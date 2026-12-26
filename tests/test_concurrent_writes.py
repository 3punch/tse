"""Two requests at once must not erase each other.

Every per-user document is one JSON value. Load, change, save as separate steps
loses writes silently, which for a decision journal is the worst possible bug.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from live import api, auth, user_store
from live import api_features as AF
from live import journal as J

N = 12


@pytest.fixture
def user(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", True)
    monkeypatch.setattr(auth, "_SECRET", b"concurrent-writes-secret")
    c = TestClient(api.app)
    r = c.post("/api/auth/register", json={"username": "writer", "password": "secret12345678"})
    assert r.status_code == 200
    return c


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", False)
    monkeypatch.setattr(auth, "MULTI_USER", False)
    monkeypatch.setattr(AF, "JOURNAL_PATH", tmp_path / "journal.json")
    monkeypatch.setattr(AF, "NOTES_PATH", tmp_path / "notes.json")
    return TestClient(api.app)


def _decision(i: int) -> dict:
    return {"symbol": "فولاد", "action": "watch", "reason": f"دلیل آزمایشی شمارهٔ {i:03d}"}


def _all_at_once(call) -> list:
    gate = threading.Barrier(N)

    def run(i):
        gate.wait()
        return call(i)

    with ThreadPoolExecutor(N) as pool:
        return list(pool.map(run, range(N)))


@pytest.mark.parametrize("who", ["user", "local"])
def test_concurrent_decisions_are_all_kept(who, request):
    c = request.getfixturevalue(who)
    codes = _all_at_once(lambda i: c.post("/api/journal", json=_decision(i)).status_code)
    assert codes == [200] * N
    reasons = {e["reason"] for e in c.get("/api/journal").json()["items"]}
    assert reasons == {_decision(i)["reason"] for i in range(N)}


@pytest.mark.parametrize("who", ["user", "local"])
def test_concurrent_notes_are_all_kept(who, request):
    c = request.getfixturevalue(who)
    codes = _all_at_once(lambda i: c.post("/api/notes", json={
        "scope": "general", "body": f"یادداشت شمارهٔ {i}"}).status_code)
    assert codes == [200] * N
    assert len(c.get("/api/notes").json()["items"]) == N


def test_a_failed_change_writes_nothing_and_releases_the_lock(tmp_path):
    db = tmp_path / "u.db"
    user_store.save_blob("u", "k", {"n": 1}, path=db)

    def boom(data):
        data["n"] = 99
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        user_store.update_blob("u", "k", {}, boom, path=db)
    assert user_store.load_blob("u", "k", {}, path=db) == {"n": 1}
    user_store.update_blob("u", "k", {}, lambda d: ({"n": d["n"] + 1}, None), path=db)
    assert user_store.load_blob("u", "k", {}, path=db) == {"n": 2}


def test_the_same_decision_twice_is_a_readable_error(user):
    assert user.post("/api/journal", json=_decision(1)).status_code == 200
    again = user.post("/api/journal", json=_decision(1))
    assert again.status_code == 422
    assert "قبلاً" in again.json()["detail"]


def test_a_crash_while_resolving_does_not_lose_the_decision(user, monkeypatch):
    def broken(*a, **k):
        raise OSError("bars unreadable")

    monkeypatch.setattr(J, "resolve", broken)
    with pytest.raises(OSError):
        user.post("/api/journal", json=_decision(1))
    assert len(user.get("/api/journal").json()["items"]) == 1


def test_limit_returns_the_newest_decisions(user):
    for i in range(4):
        user.post("/api/journal", json=_decision(i))
    items = user.get("/api/journal", params={"limit": 2}).json()["items"]
    assert [e["reason"] for e in items] == [_decision(2)["reason"], _decision(3)["reason"]]


def test_merge_keeps_new_rows_and_does_not_revive_deleted_ones():
    snapshot = {"entries": [{"id": "a", "status": "resolved", "return_pct": 1.0},
                            {"id": "gone", "status": "resolved"}]}
    current = {"entries": [{"id": "a", "status": "open"}, {"id": "new", "status": "open"}]}
    out = J.merge_resolved(current, snapshot)["entries"]
    assert [(e["id"], e["status"]) for e in out] == [("a", "resolved"), ("new", "open")]


def test_each_symbol_is_read_once_until_its_file_changes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(J, "_compute_adjusted_closes",
                        lambda d, s: calls.append(s) or ([("2026-01-01", 1.0)], []))
    J._cached_closes.cache_clear()
    f = tmp_path / "فولاد.parquet"
    f.write_bytes(b"1")
    entries = [{"symbol": "فولاد", "status": "open", "decided_at": "2026-02-01"}] * 20
    J.resolve({"entries": entries}, bars_dir=tmp_path)
    assert calls == ["فولاد"]
    time.sleep(0.01)
    f.write_bytes(b"22")
    J.resolve({"entries": entries}, bars_dir=tmp_path)
    assert calls == ["فولاد"] * 2
    J._cached_closes.cache_clear()
