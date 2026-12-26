"""Watchlist edits from the bot and the API must not lose concurrent changes."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from live import api, api_features as AF, auth, telegram

N = 16
SYMS = ["فولاد", "عیار", "شستا", "وبملت", "خودرو", "فملی", "کگل", "شپنا",
        "پارس", "فارس", "تاپیکو", "میدکو", "کچاد", "وامید", "شبندر", "وغدیر"]


def test_concurrent_adds_for_a_user_all_survive(tmp_path):
    udb = tmp_path / "users.db"
    gate = threading.Barrier(N)

    def add(i):
        gate.wait()
        return AF.change_watchlist("u1", add=SYMS[i], users_db_path=udb)

    with ThreadPoolExecutor(max_workers=N) as pool:
        results = list(pool.map(add, range(N)))

    assert {r[0] for r in results} == {"added"}
    blob = telegram._BOT._user_watchlist("u1", users_db_path=udb)
    assert set(blob) == set(SYMS) and len(blob) == N


def test_concurrent_adds_and_removes_on_local_file(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    monkeypatch.setattr(AF, "WATCHLIST_PATH", path)
    monkeypatch.setattr(AF, "_universe", lambda: SYMS + ["زنگان"])
    AF.change_watchlist("local", add="زنگان")
    gate = threading.Barrier(N + 1)

    def run(i):
        gate.wait()
        if i < N:
            return AF.change_watchlist("local", add=SYMS[i])[0]
        return AF.change_watchlist("local", remove="زنگان")[0]

    with ThreadPoolExecutor(max_workers=N + 1) as pool:
        statuses = list(pool.map(run, range(N + 1)))

    assert set(statuses) == {"added", "removed"}
    saved = json.loads(path.read_text(encoding="utf-8"))["symbols"]
    assert sorted(saved) == sorted(SYMS)
    assert AF._load_watchlist() == saved


@pytest.mark.parametrize("existing,sym,expected_status,expected_reply", [
    ([], "فولاد", "added", "به واچ لیست اضافه شد"),
    (["فولاد"], "فولاد", "present", "از قبل در واچ لیست است"),
    ([], "دوغ", "unknown", "قابل پشتیبانی نیست"),
])
def test_bot_watch_replies_and_storage(tmp_path, monkeypatch, existing, sym,
                                       expected_status, expected_reply):
    path = tmp_path / "watchlist.json"
    monkeypatch.setattr(AF, "WATCHLIST_PATH", path)
    monkeypatch.setattr(AF, "_universe", lambda: ["فولاد", "عیار"])
    for s in existing:
        AF.change_watchlist("local", add=s)

    sp = tmp_path / "state.json"
    telegram.save_user_state("local", {"chat_id": 555, "prefs": {}}, state_path=sp)

    sent = []

    def fake_client(method, api_method, *, params=None, payload=None, timeout=15.0):
        if api_method == "getUpdates":
            ups = [{"update_id": 1,
                    "message": {"chat": {"id": 555}, "text": f"/watch {sym}"}}]
            return {"ok": True, "result": ups}
        sent.append(payload)
        return {"ok": True, "result": {"message_id": len(sent)}}

    telegram.poll_once(client=fake_client, state_path=sp, users_db_path=tmp_path / "u.db")
    assert len(sent) == 1 and expected_reply in sent[0]["text"]
    saved = json.loads(path.read_text(encoding="utf-8"))["symbols"] if path.exists() else []
    if expected_status in ("added", "present"):
        assert sym in saved
    else:
        assert sym not in saved


def test_watchlist_respects_cap_and_unwatch_is_honest(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    monkeypatch.setattr(AF, "WATCHLIST_PATH", path)
    monkeypatch.setattr(AF, "MAX_WATCHLIST", 2)
    monkeypatch.setattr(AF, "_universe", lambda: ["فولاد", "عیار", "شستا"])
    assert AF.change_watchlist("local", add="فولاد")[0] == "added"
    assert AF.change_watchlist("local", add="عیار")[0] == "added"
    status, cur = AF.change_watchlist("local", add="شستا")
    assert status == "full" and cur == ["فولاد", "عیار"]
    assert AF.change_watchlist("local", remove="شستا")[0] == "absent"
    assert AF.change_watchlist("local", remove="عیار")[0] == "removed"
    assert AF._load_watchlist() == ["فولاد"]


def test_api_put_and_bot_add_do_not_corrupt_each_other(tmp_path, monkeypatch):
    path = tmp_path / "watchlist.json"
    monkeypatch.setattr(AF, "WATCHLIST_PATH", path)
    monkeypatch.setattr(AF, "_universe", lambda: SYMS)
    monkeypatch.setattr(auth, "ENABLED", False)
    monkeypatch.setattr(auth, "MULTI_USER", False)
    client = TestClient(api.app)

    def op(i):
        if i % 2:
            return AF.change_watchlist("local", add=SYMS[i])[0]
        r = client.put("/api/watchlist", json={"symbols": ["فولاد"]})
        assert r.status_code == 200
        return "put"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(op, range(16)))

    on_disk = json.loads(path.read_text(encoding="utf-8"))["symbols"]
    assert isinstance(on_disk, list) and all(isinstance(s, str) for s in on_disk)
