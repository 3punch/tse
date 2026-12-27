"""Beginner-facing analysis projection: narrow DTO, honest defaults, no writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from live import analysis, db


def _seed(tmp_path: Path) -> Path:
    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        for sym in ("فولاد", "وبملت", "فارس"):
            con.execute(
                "INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                (f"code-{sym}", sym, sym))
            base, step, value = ((100, 2, 1000) if sym == "فولاد" else
                                 (100, 1, 100000) if sym == "وبملت" else
                                 (100, 1.5, 10000))
            closes = [base + step * i for i in range(7)]
            for i, close in enumerate(closes, 1):
                con.execute(
                    "INSERT OR IGNORE INTO bars_daily"
                    " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (f"code-{sym}", f"202611{i:02d}", close, close + 1,
                     close - 1, close, 100 + i, value + i, 10))
            con.execute(
                "INSERT OR IGNORE INTO quotes"
                " (ins_code,d_even,h_even,open,high,low,close,last,ref,volume,"
                " value,trade_count,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"code-{sym}", 20261107, 123000, closes[-1], closes[-1] + 1,
                 closes[-2], closes[-1], closes[-1], closes[-2], 107,
                 (value + 7) * closes[-1], 10, "مجاز"))
    return path


def test_defaults_and_goal_presets():
    p = analysis.translate()
    assert p["choices"] == {
        "goal": "balanced", "horizon": "medium", "risk": "medium",
        "score": "normal", "complete_data_only": True, "show_halted": False,
        "max_candidates": 5, "liquidity": "medium",
        "min_liquidity": 0, "cost": "main", "as_of": None}
    assert p["params"]["weights"]["liquidity"] == 0.20
    assert p["params"]["min_score"] == 0.15

    calm = analysis.translate(goal="calm")["params"]
    assert calm["max_candidates"] == 3
    assert calm["risk_tolerance"] == "conservative"
    assert calm["weights"]["liquidity"] == 0.10
    responsive = analysis.translate(goal="responsive")["params"]
    assert responsive["max_candidates"] == 8
    assert responsive["weights"]["liquidity"] == 0.40


def test_advanced_controls_translate():
    p = analysis.translate(min_liquidity=10_000_000_000, cost="stress",
                           as_of="2026-12-05")
    assert p["params"]["min_liquidity"] == 10_000_000_000
    assert p["params"]["cost_scenario"] == "stress"
    assert p["params"]["as_of"] == 20261205
    assert p["choices"]["cost"] == "stress"
    with pytest.raises(ValueError):
        analysis.translate(min_liquidity=123)
    with pytest.raises(ValueError):
        analysis.translate(cost="free")
    with pytest.raises(ValueError):
        analysis.translate(as_of="2026/12/05")


def test_advanced_controls_translate():
    p = analysis.translate(min_liquidity=10_000_000_000, cost="stress",
                           as_of="2026-12-05")
    assert p["params"]["min_liquidity"] == 10_000_000_000
    assert p["params"]["cost_scenario"] == "stress"
    assert p["params"]["as_of"] == 20261205
    assert p["choices"]["cost"] == "stress"
    with pytest.raises(ValueError):
        analysis.translate(min_liquidity=123)
    with pytest.raises(ValueError):
        analysis.translate(cost="free")
    with pytest.raises(ValueError):
        analysis.translate(as_of="2026/12/05")


def test_explicit_controls_override_goal():
    p = analysis.translate(goal="calm", risk="high", limit=8, score="easy")
    assert p["params"]["risk_tolerance"] == "aggressive"
    assert p["params"]["max_candidates"] == 8
    assert p["params"]["min_score"] == 0.0


def test_invalid_choices_are_rejected():
    for kwargs in ({"goal": "nope"}, {"horizon": "forever"},
                   {"risk": "wild"}, {"limit": 99}, {"liquidity": "huge"}):
        with pytest.raises(ValueError):
            analysis.translate(**kwargs)
    with pytest.raises(ValueError):
        analysis.translate(complete="maybe")


def test_reason_for_uses_only_whitelisted_persian():
    candidate = {
        "ranking_contributions": [
            {"name": "primary_model_or_baseline", "value": 0.8},
            {"name": "liquidity", "value": 0.7},
            {"name": "data_quality", "value": 1.0}],
        "risk_flags": ["stale_bars", "unknown_flag"],
        "data_quality_flags": [],
    }
    reason, warnings = analysis.reason_for(candidate)
    assert "روند قیمتی" in reason and "نقدینگی" in reason
    assert warnings == ["توجه: اطلاعات روزانه روزآمد نیست؛ فقط رصد."]
    assert "unknown_flag" not in " ".join(warnings)


def test_build_simple_dto_is_narrow(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        out = analysis.build_simple(con)
    assert set(out) == {"ok", "view", "notice", "choices", "as_of", "symbols",
                        "empty_message", "what_if", "disclaimer"}
    assert out["view"] == "review" and out["symbols"]
    assert set(out["symbols"][0]) == {
        "symbol", "reason", "warnings", "change_pct", "value_median_20",
        "confidence", "horizon_sessions"}
    assert set(out["what_if"]) == {"setting", "alternative", "entered",
                                   "left", "note"}
    raw = json.dumps(out, ensure_ascii=False)
    for token in ("rule_hash", "explanation_hash", "UNVALIDATED",
                  "h3_triple", "percentile", "shadow"):
        assert token not in raw


def test_watchlist_only_filters_display(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        full = analysis.build_simple(con)
        picked = analysis.build_simple(con, watchlist="فولاد")
    assert picked["symbols"] and all(s["symbol"] == "فولاد"
                                     for s in picked["symbols"])
    assert len(picked["symbols"]) <= len(full["symbols"])


def test_what_if_uses_opposite_risk(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        low = analysis.build_simple(con, risk="low")
        high = analysis.build_simple(con, risk="high")
    assert low["what_if"]["alternative"] == "high"
    assert high["what_if"]["alternative"] == "low"
    assert "ادعای سودآوری نیست" in low["what_if"]["note"]


def test_endpoint_and_legacy_routes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from live import api, engine

    path = _seed(tmp_path)
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(engine, "loop", lambda *a, **k: None)

    client = TestClient(api.app)          # no `with`: lifespan must not run
    r = client.get("/api/analysis", params={"goal": "balanced"})
    assert r.status_code == 200
    assert r.json()["view"] == "review"
    bad = client.get("/api/analysis", params={"goal": "nope"})
    assert bad.status_code == 422
    for path_name in ("/api/advisor/core", "/api/advisor", "/api/explain",
                      "/api/product", "/api/symbols", "/workbench"):
        assert client.get(path_name).status_code == 200


def test_no_untranslated_quotation_in_notes(tmp_path):
    con_path = _seed(tmp_path)
    with db.connect(con_path) as con:
        dto = analysis.build_simple(con)
    assert "quotation" not in dto["what_if"]["note"]
    assert "نقل قول" in dto["what_if"]["note"]


def test_build_simple_exposes_real_numeric_evidence(tmp_path):
    con_path = _seed(tmp_path)
    with db.connect(con_path) as con:
        dto = analysis.build_simple(con)
    first = dto["symbols"][0]
    assert isinstance(first["change_pct"], (int, float))
    assert isinstance(first["value_median_20"], (int, float))
    assert first["value_median_20"] >= 0
    assert first["confidence"] in ("low", "medium")
    assert first["horizon_sessions"] == 3
    assert "\u200c" not in first["reason"]
