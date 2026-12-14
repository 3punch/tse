"""Notes: user text, never a trading input."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from live import notes as N


@pytest.fixture
def store(tmp_path):
    return tmp_path / "notes.json"


@pytest.fixture
def client(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from live import api_features as F

    monkeypatch.setattr(F, "NOTES_PATH", store)
    app = FastAPI()
    app.include_router(F.router)
    return TestClient(app)


def test_note_requires_a_target_except_for_general(store):
    with pytest.raises(N.NotesError):
        N.validate({"scope": "symbol", "title": "x", "body": "some text"})
    note = N.validate({"scope": "general", "title": "x", "body": "some text"})
    assert note["scope"] == "general" and note["target"] == ""


def test_tags_are_normalised_and_bounded(store):
    note = N.validate({"body": "متن کافی", "tags": " Riske, #Riske, ریسک "})
    assert note["tags"] == ["Riske", "ریسک"]
    with pytest.raises(N.NotesError):
        N.validate({"body": "متن", "tags": [f"t{i}" for i in range(20)]})


def test_query_filters_and_pinned_sort(store):
    data = N.load(store)
    for body, scope, target, tag, pinned in [
        ("first", "symbol", "فولاد", "risk", False),
        ("second", "news", "x1", "macro", True),
        ("third", "symbol", "وبملت", "risk", False),
    ]:
        data, _ = N.add(data, {"body": body, "scope": scope, "target": target,
                               "tags": tag, "pinned": pinned})
    assert {n["body"] for n in N.query(data, scope="symbol")} == {"third", "first"}
    assert {n["body"] for n in N.query(data, tag="risk")} == {"third", "first"}
    assert [n["body"] for n in N.query(data, q="second")] == ["second"]
    assert N.query(data)[0]["body"] == "second"  # pinned first


def test_atomic_save_and_corrupt_file_degrades(store):
    data, _ = N.add(N.load(store), {"body": "saved"})
    N.save(data, store)
    assert N.load(store)["notes"][0]["body"] == "saved"
    store.write_text("{broken", encoding="utf-8")
    assert N.load(store)["degraded"] is True


def test_api_crud_search_and_export(client):
    r = client.post("/api/notes", json={
        "scope": "symbol", "target": "فولاد", "target_label": "فولاد",
        "title": "کاهش حاشیه", "body": "اگر تقاضا کم شد، بررسی مجدد.",
        "tags": "risk, فولاد", "pinned": True})
    assert r.status_code == 200
    nid = r.json()["entry"]["id"]

    r = client.get("/api/notes", params={"q": "حاشیه", "tag": "risk"})
    assert r.status_code == 200 and len(r.json()["items"]) == 1
    assert r.json()["summary"]["by_scope"]["symbol"] == 1

    r = client.patch(f"/api/notes/{nid}", json={"body": "متن بهروزشده",
                                               "pinned": False})
    assert r.status_code == 200 and r.json()["entry"]["body"] == "متن بهروزشده"

    r = client.get("/api/notes/export")
    assert r.status_code == 200
    assert "charset" not in r.headers.get("content-disposition", "")
    assert json.loads(r.text)["notes"][0]["id"] == nid

    assert client.delete(f"/api/notes/{nid}").status_code == 200
    assert client.delete(f"/api/notes/{nid}").status_code == 404


def test_api_rejects_a_bad_note(client):
    r = client.post("/api/notes", json={"scope": "symbol", "body": "متن"})
    assert r.status_code == 422
