"""Two requests at once must not erase each other.

Every per-user document is one JSON value. Load, change, save as separate steps
loses writes silently, which for per-user notes is a real bug.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from live import api, auth, user_store
from live import api_features as AF
from live import capital_actions as CA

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
    monkeypatch.setattr(AF, "NOTES_PATH", tmp_path / "notes.json")
    return TestClient(api.app)


def _all_at_once(call) -> list:
    gate = threading.Barrier(N)

    def run(i):
        gate.wait()
        return call(i)

    with ThreadPoolExecutor(N) as pool:
        return list(pool.map(run, range(N)))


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


def test_each_symbol_is_read_once_until_its_file_changes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(CA, "_compute_adjusted_closes",
                        lambda d, s: calls.append(s) or ([("2026-01-01", 1.0)], []))
    CA._cached_closes.cache_clear()
    f = tmp_path / "فولاد.parquet"
    f.write_bytes(b"1")
    CA.adjusted_closes(tmp_path, "فولاد")
    CA.adjusted_closes(tmp_path, "فولاد")
    assert calls == ["فولاد"]
    time.sleep(0.01)
    f.write_bytes(b"22")
    CA.adjusted_closes(tmp_path, "فولاد")
    assert calls == ["فولاد"] * 2
    CA._cached_closes.cache_clear()
