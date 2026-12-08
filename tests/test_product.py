"""Tests for the public personal-investor product layer."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import product
from live.api import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    """No lifespan, no real book, no market access.

    `with TestClient(app)` used to run the real startup: db.init() on
    live/paper.db, history.backfill(), symbols.rebuild() and a daemon
    engine.loop -> tsetmc.snapshot(). None of that is needed to exercise the
    product routes. Starlette runs lifespan only inside `TestClient.__enter__`,
    so a client built without `with` serves requests with no startup work.
    """
    from live import db, engine
    from live.sources import tsetmc

    db_path = tmp_path / "paper.db"
    db.init(db_path)
    real_connect, real_session = db.connect, db.session
    # db.init/connect/session bind their DB_PATH default at import time, so the
    # module functions must be patched; changing the constant alone does nothing.
    monkeypatch.setattr(db, "init", lambda *a, **k: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(db_path))

    def _no_market(*a, **k):
        raise AssertionError("test isolation breached: live market access")

    monkeypatch.setattr(tsetmc, "snapshot", _no_market)
    engine_calls: list[tuple] = []
    monkeypatch.setattr(engine, "loop",
                        lambda *a, **k: engine_calls.append((a, k)))
    yield TestClient(app)          # no `with`: the real lifespan must not run
    assert engine_calls == [], "engine.loop was started by the test suite"


def test_product_info_is_public_and_honest(tmp_path, monkeypatch):
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "profile.json")
    d = product.product_info()
    assert d["mode"] == "public-assistant"
    assert "خرید یا فروش" in d["disclaimer"]
    assert [p["id"] for p in d["plans"]] == ["demo", "plus", "team"]
    assert d["profile"]["risk"] in {"محافظهکار", "متعادل", "جسور"}


def test_profile_roundtrip_and_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "profile.json")
    profile, errors = product.save_profile({
        "risk": "متعادل", "goal": "کم هزینه",
        "watchlist": ["فولاد", "وبملت"],
    })
    assert errors == []
    assert profile["risk"] == "متعادل"
    assert product.load_profile()["watchlist"] == ["فولاد", "وبملت"]
    _, errors = product.save_profile({"risk": "invalid", "nope": 1})
    assert len(errors) == 2


def test_brief_uses_only_existing_data(tmp_path, monkeypatch):
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "profile.json")
    b = product.brief(
        {"market": "closed", "decision_mode": "llm",
         "cost_scenario": "stress", "counts": {"events": 4}},
        [{"symbol": "فولاد", "name": "Foolad", "change_pct": 0.01,
          "halted": False, "score": {"rank": 1, "score": 0.95}}],
        [{"llm_veto": 1}],
        {"watchlist": ["فولاد"]},
    )
    assert b["symbol_count"] == 1 and b["event_count"] == 4
    assert b["top"][0]["symbol"] == "فولاد"
    assert any("تنش" in m for m in b["messages"])
    assert any("veto" in m or "رد" in m for m in b["messages"])


def test_product_routes(tmp_path, monkeypatch, client):
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "profile.json")
    home = client.get("/")
    assert home.status_code == 200
    assert "همراه سرمایه" in home.text
    assert 'id="goal"' in home.text          # / now serves the simple view
    assert client.get("/product").text == home.text
    assert client.get("/workbench").status_code == 200
    assert client.get("/api/product").json()["brand"] == "همراه سرمایه"
    r = client.post("/api/product/profile", json={"risk": "متعادل"})
    assert r.status_code == 200 and r.json()["profile"]["risk"] == "متعادل"
    bad = client.post("/api/product/profile", json={"risk": "nope"})
    assert bad.status_code == 422
    # The write went to the temp profile, never runtime_config/product_profile.json.
    assert (tmp_path / "profile.json").exists()
