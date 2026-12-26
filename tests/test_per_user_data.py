"""Each registered user sees and changes only their own data."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from live import api, artifacts, auth, portfolio, product, profile, user_store

HOLDING = {"symbol": "فولاد", "shares": 100, "avg_cost": 1000}
RULE = {"id": "my-rule", "kind": "python", "name": "mine", "fmt": "py",
        "content": "def signal(row):\n    return row['ret_5d']\n"}


@pytest.fixture
def join(tmp_path, monkeypatch):
    monkeypatch.setattr(user_store, "USERS_DB_PATH", tmp_path / "users.db")
    monkeypatch.setattr(profile, "PROFILE_PATH", tmp_path / "profile.json")
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "product.json")
    monkeypatch.setenv("TSE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("TSE_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(auth, "ALLOW_REGISTER", True)
    monkeypatch.setattr(auth, "_SECRET", b"per-user-secret")
    monkeypatch.setattr(portfolio, "_quotes", lambda symbols: {
        x: {"last": 1200.0, "close": 1200.0, "d_even": 20261220} for x in symbols})
    auth._RATE_EVENTS.clear()

    def _join(name: str) -> TestClient:
        c = TestClient(api.app)
        r = c.post("/api/auth/register", json={"username": name, "password": "secret12345678"})
        assert r.status_code == 200
        c.uid = r.json()["user_id"]
        return c
    return _join


def _symbols(client) -> list[str]:
    return [r["symbol"] for r in client.get("/api/portfolio").json()["items"]]


def test_a_saved_holding_shows_up_for_its_owner_only(join):
    ali, sara = join("ali"), join("sara")
    assert ali.put("/api/profile", json={"portfolio": [HOLDING]}).status_code == 200
    assert _symbols(ali) == ["فولاد"]
    assert _symbols(sara) == []


def test_the_operators_file_never_shows_in_a_users_portfolio(join):
    profile.save_profile({"portfolio": [HOLDING]})
    assert _symbols(join("ali")) == []


def test_price_alerts_are_kept_and_checked_per_user(join):
    ali, sara = join("ali"), join("sara")
    rule = {"symbol": "فولاد", "kind": "above", "value": 1.0}
    r = ali.put("/api/profile", json={"alerts": [rule]})
    assert r.status_code == 200
    assert ali.get("/api/profile").json()["alerts"][0]["symbol"] == "فولاد"
    assert json.dumps(ali.get("/api/alerts/check").json(), ensure_ascii=False).count("فولاد")
    assert "فولاد" not in json.dumps(sara.get("/api/alerts/check").json(), ensure_ascii=False)
    # another section must not wipe them
    ali.put("/api/profile", json={"watchlist": ["شستا"]})
    assert len(ali.get("/api/profile").json()["alerts"]) == 1
    assert ali.put("/api/profile", json={"alerts": [{**rule, "kind": "x"}]}).status_code == 422


def test_watchlist_export_is_the_callers(join):
    ali, sara = join("ali"), join("sara")
    ali.put("/api/profile", json={"watchlist": ["فولاد"]})
    assert "فولاد" in ali.get("/api/export/watchlist.csv").text
    assert "فولاد" not in sara.get("/api/export/watchlist.csv").text


def test_a_symbol_that_left_the_universe_neither_blocks_nor_vanishes(join):
    ali = join("ali")
    gone = {**HOLDING, "symbol": "حذف‌شده"}
    user_store.save_blob(ali.uid, "profile", {**profile._default(), "portfolio": [gone]})
    assert ali.put("/api/profile", json={"watchlist": ["فولاد"]}).status_code == 200
    assert _symbols(ali) == ["حذف‌شده"]


def test_product_profile_is_per_user_and_validated(join):
    ali, sara = join("ali"), join("sara")
    start = sara.get("/api/product").json()["profile"]
    risk = min(product._ALLOWED["risk"] - {start["risk"]})
    assert ali.post("/api/product/profile", json={"risk": risk}).status_code == 200
    assert ali.get("/api/product").json()["profile"]["risk"] == risk
    assert sara.get("/api/product").json()["profile"] == start
    assert ali.post("/api/product/profile", json={"risk": "nonsense"}).status_code == 422
    assert ali.post("/api/product/profile", json={"junk": 1}).status_code == 422
    assert ali.get("/api/product").json()["profile"]["risk"] == risk


def test_sections_saved_at_once_all_survive(join):
    ali = join("ali")
    patches = [{"watchlist": ["فولاد"]}, {"portfolio": [HOLDING]},
               {"alerts": [{"symbol": "فولاد", "kind": "below", "value": 5}]}]
    for _ in range(5):
        user_store.save_blob(ali.uid, "profile", profile._default())
        gate = threading.Barrier(len(patches))

        def put(p, gate=gate):
            gate.wait()
            return ali.put("/api/profile", json=p).status_code

        with ThreadPoolExecutor(len(patches)) as pool:
            assert list(pool.map(put, patches)) == [200] * 3
        saved = ali.get("/api/profile").json()
        assert [len(saved[k]) for k in ("watchlist", "portfolio", "alerts")] == [1, 1, 1]


# --- scripts ---------------------------------------------------------------
def test_scripts_with_the_same_id_do_not_meet(join):
    ali, sara = join("ali"), join("sara")
    assert ali.post("/api/scripts", json=RULE).status_code == 200
    assert sara.get("/api/scripts").json()["items"] == []
    assert sara.get("/api/scripts/my-rule").status_code == 404
    assert sara.delete("/api/scripts/my-rule").status_code == 404
    assert sara.post("/api/scripts", json={**RULE, "name": "hers"}).status_code == 200
    assert ali.get("/api/scripts/my-rule").json()["name"] == "mine"
    assert sara.delete("/api/scripts/my-rule").status_code == 200
    assert ali.get("/api/scripts/my-rule").status_code == 200


def test_a_taken_id_is_replaced_only_on_request(join):
    ali = join("ali")
    ali.post("/api/scripts", json=RULE)
    r = ali.post("/api/scripts", json={**RULE, "name": "second"})
    assert r.status_code == 409 and r.json()["exists"] is True
    assert ali.get("/api/scripts/my-rule").json()["name"] == "mine"
    assert ali.post("/api/scripts", json={**RULE, "name": "second",
                                          "overwrite": True}).status_code == 200
    assert ali.get("/api/scripts/my-rule").json()["name"] == "second"


@pytest.mark.parametrize("bad", [None, "", "missing"])
def test_a_script_without_an_id_is_refused(join, bad):
    ali = join("ali")
    body = {k: v for k, v in RULE.items() if k != "id"}
    if bad != "missing":
        body["id"] = bad
    assert ali.post("/api/scripts", json=body).status_code == 422
    assert ali.get("/api/scripts").json()["items"] == []


def test_run_history_is_per_user(join):
    ali, sara = join("ali"), join("sara")
    artifacts.append_audit({"kind": "dsl"}, owner=ali.uid)
    with artifacts._audit_path().open("a", encoding="utf-8") as fh:
        fh.write('{"kind": "old line without an owner"}\n')
    assert len(ali.get("/api/scripts/audit").json()["items"]) == 1
    assert sara.get("/api/scripts/audit").json()["items"] == []
    assert len(artifacts.read_audit()) == 1


@pytest.mark.parametrize("owner", ["../x", "", "a/b", "..", None])
def test_owner_cannot_leave_the_folder(join, owner):
    with pytest.raises(ValueError):
        artifacts.list_artifacts(owner=owner)


# --- single user -----------------------------------------------------------
def test_saving_the_watchlist_keeps_the_rest_in_single_user_mode(join, monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", False)
    c = TestClient(api.app)
    c.put("/api/profile", json={"portfolio": [HOLDING]})
    c.put("/api/profile", json={"watchlist": ["فولاد"], "controls": {}})
    assert _symbols(c) == ["فولاد"]
    c.put("/api/profile", json={"portfolio": []})
    assert _symbols(c) == [] and c.get("/api/profile").json()["watchlist"] == ["فولاد"]
