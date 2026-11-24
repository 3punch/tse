"""Tests for the public personal-investor product layer."""

from __future__ import annotations

from fastapi.testclient import TestClient

from live import product
from live.api import app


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


def test_product_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(product, "PROFILE_PATH", tmp_path / "profile.json")
    with TestClient(app) as c:
        assert c.get("/").status_code == 200
        assert "همراه سرمایه" in c.get("/").text
        assert c.get("/workbench").status_code == 200
        assert c.get("/api/product").json()["brand"] == "همراه سرمایه"
        r = c.post("/api/product/profile", json={"risk": "متعادل"})
        assert r.status_code == 200 and r.json()["profile"]["risk"] == "متعادل"
        bad = c.post("/api/product/profile", json={"risk": "nope"})
        assert bad.status_code == 422
