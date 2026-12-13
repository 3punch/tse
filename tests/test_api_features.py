"""Tests for the HTTP surface added in live/api_features.py.

The router is exercised through a bare FastAPI app with only this router
mounted, so no database, no startup, and no market access is involved. File
stores are pointed at tmp_path through the env variables the module reads.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI                     # noqa: E402
from fastapi.testclient import TestClient        # noqa: E402

from live import api_features as F               # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REAL = ROOT / "final_5min" / "فولاد.parquet"

needs_data = pytest.mark.skipif(not REAL.exists(),
                                reason="real bar store not present")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "WATCHLIST_PATH", tmp_path / "watchlist.json")
    monkeypatch.setattr(F, "ALERT_RULES_PATH", tmp_path / "rules.json")
    monkeypatch.setattr(F, "ALERT_LOG_PATH", tmp_path / "log.json")
    app = FastAPI()
    app.include_router(F.router)
    return TestClient(app)


# --------------------------------------------------------------------------
# Routing
# --------------------------------------------------------------------------
def test_literal_health_route_is_not_swallowed_by_the_symbol_route(client):
    """`/api/bars/health` used to match `/api/bars/{symbol}` and answer 422.

    A literal path declared after a parameterised one does not win, so the
    health route lives at its own name. This test pins that ordering bug.
    """
    r = client.get("/api/market/bars-store")
    assert r.status_code == 200
    body = r.json()
    assert "timeframes" in body
    assert r.status_code != 422


def test_unknown_symbol_is_rejected_before_touching_disk(client):
    r = client.get("/api/bars/دوغ")
    assert r.status_code == 422
    assert "universe" in r.json()["detail"]


def test_unknown_timeframe_is_rejected(client):
    r = client.get("/api/bars/فولاد", params={"timeframe": "3d"})
    assert r.status_code == 422


# --------------------------------------------------------------------------
# Bars
# --------------------------------------------------------------------------
@needs_data
def test_bars_returns_records_with_metadata(client):
    # the endpoint clamps limit to [10, 2000]: fewer than a handful of bars is
    # never a useful chart, and the floor is enforced server-side on purpose
    r = client.get("/api/bars/فولاد", params={"timeframe": "1w", "limit": 10})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["timeframe"] == "1w"
    assert len(body["bars"]) == 10
    row = body["bars"][0]
    assert {"date", "open", "high", "low", "close", "flat_share",
            "open_source"} <= set(row)
    assert body["meta"]["window"]["source"] == "derived"
    assert body["meta"]["notice"]


@needs_data
def test_bars_limit_is_bounded(client):
    r = client.get("/api/bars/فولاد", params={"limit": 99999})
    assert r.status_code == 200
    assert r.json()["meta"]["shown"] <= 2000


# --------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------
@needs_data
def test_features_returns_summary_and_coverage(client):
    r = client.get("/api/features/عیار")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["ok"] is True
    assert 0 <= body["coverage"]["rsi14"] <= 1
    assert "notice" in body


@needs_data
def test_feature_history_rejects_an_unknown_column(client):
    r = client.get("/api/features/فولاد/history", params={"columns": "Close,moon"})
    assert r.status_code == 422
    assert "moon" in r.json()["detail"]


@needs_data
def test_feature_history_is_json_safe(client):
    r = client.get("/api/features/فولاد/history",
                   params={"columns": "Close,rsi14,adx14", "limit": 20})
    assert r.status_code == 200
    body = r.json()
    assert len(body["dates"]) == len(body["series"]["Close"])
    json.dumps(body)                       # must not raise on NaN


# --------------------------------------------------------------------------
# Screener
# --------------------------------------------------------------------------
def test_presets_are_exposed_with_their_questions(client):
    r = client.get("/api/screener/presets")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) >= 10
    assert all(i["question"] for i in items)


@needs_data
def test_screener_returns_no_composite_score(client):
    r = client.get("/api/screener", params={"preset": "liquid", "limit": 3})
    assert r.status_code == 200
    body = r.json()
    for item in body["items"]:
        assert not any(k == "score" or k.endswith("_score") for k in item)
    assert "caveat" in body


def test_screener_rejects_an_unknown_preset(client):
    r = client.get("/api/screener", params={"preset": "guaranteed_win"})
    assert r.status_code == 422


@needs_data
def test_market_summary_says_it_is_not_a_forecast(client):
    r = client.get("/api/market/summary")
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["ok"] is True
    assert "پیش بینی" in body["summary"]["notice"]


# --------------------------------------------------------------------------
# Watchlist
# --------------------------------------------------------------------------
def test_watchlist_starts_empty(client):
    r = client.get("/api/watchlist")
    assert r.status_code == 200
    assert r.json()["symbols"] == []


def test_watchlist_save_and_reload(client):
    r = client.put("/api/watchlist", json={"symbols": ["فولاد", "عیار", "فولاد"]})
    assert r.status_code == 200
    assert r.json()["symbols"] == ["فولاد", "عیار"], "duplicates collapse"
    assert client.get("/api/watchlist").json()["symbols"] == ["فولاد", "عیار"]


def test_watchlist_rejects_an_unknown_symbol(client):
    r = client.put("/api/watchlist", json={"symbols": ["فولاد", "دوغ"]})
    assert r.status_code == 422
    assert "دوغ" in r.json()["detail"]


def test_watchlist_rejects_a_non_list(client):
    assert client.put("/api/watchlist", json={"symbols": "فولاد"}).status_code == 422


def test_watchlist_write_is_atomic(client, tmp_path):
    client.put("/api/watchlist", json={"symbols": ["فولاد"]})
    assert (tmp_path / "watchlist.json").exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_a_corrupt_watchlist_file_degrades_to_empty(client, tmp_path):
    (tmp_path / "watchlist.json").write_text("{not json", encoding="utf-8")
    r = client.get("/api/watchlist")
    assert r.status_code == 200
    assert r.json()["symbols"] == []


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------
def test_alert_kinds_are_offered_to_the_ui(client):
    r = client.get("/api/alerts/rules")
    assert r.status_code == 200
    kinds = r.json()["kinds"]
    assert "condition_broken" in kinds
    assert "price_above" in kinds


def test_saving_an_invalid_rule_returns_the_persian_reason(client):
    r = client.put("/api/alerts/rules",
                   json={"rules": [{"kind": "price_above", "symbol": "دوغ",
                                    "value": 100}]})
    assert r.status_code == 422
    assert "نماد" in r.json()["detail"]


def test_saving_and_listing_rules_roundtrips(client):
    rule = {"kind": "condition_broken", "symbol": "فولاد", "value": 2380,
            "note": "حد ضرر خودم"}
    assert client.put("/api/alerts/rules", json={"rules": [rule]}).status_code == 200
    got = client.get("/api/alerts/rules").json()["rules"]
    assert len(got) == 1
    assert got[0]["value"] == 2380
    assert got[0]["note"] == "حد ضرر خودم"


def test_a_saved_rule_that_stops_validating_is_dropped_not_crashing(client, tmp_path):
    (tmp_path / "rules.json").write_text(json.dumps({"rules": [
        {"kind": "price_above", "symbol": "دوغ", "value": 1},
        {"kind": "price_above", "symbol": "فولاد", "value": 1},
    ]}), encoding="utf-8")
    r = client.get("/api/alerts/rules")
    assert r.status_code == 200
    assert [x["symbol"] for x in r.json()["rules"]] == ["فولاد"]


def test_evaluate_with_no_rules_is_silent_not_reassuring(client):
    r = client.get("/api/alerts/evaluate")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 0
    assert "امن" in body["notice"], "silence must not be sold as safety"


@needs_data
def test_evaluate_fires_a_condition_break_and_logs_it(client):
    client.put("/api/alerts/rules", json={"rules": [
        {"kind": "condition_broken", "symbol": "فولاد", "value": 999_999}]})
    r = client.get("/api/alerts/evaluate", params={"persist": True})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1
    assert body["items"][0]["severity"] == "critical"
    hist = client.get("/api/alerts/history").json()
    assert hist["count"] == 1


@needs_data
def test_cooldown_stops_the_second_poll_from_repeating(client):
    client.put("/api/alerts/rules", json={"rules": [
        {"kind": "condition_broken", "symbol": "فولاد", "value": 999_999,
         "cooldown_h": 24}]})
    assert client.get("/api/alerts/evaluate", params={"persist": True}).json()["count"] == 1
    assert client.get("/api/alerts/evaluate", params={"persist": True}).json()["count"] == 0


def test_screener_build_is_cached_per_store_signature(monkeypatch):
    """The features tab must not recompute 34 symbols on every request."""
    F._build_cached.cache_clear()
    calls = []

    def _fake_build(**kwargs):
        calls.append(kwargs)
        return ([{"symbol": "فولاد"}], [])

    monkeypatch.setattr(F.screener_mod, "build", _fake_build)
    first = F._build_cached(("فولاد.parquet", 1, 10), "1d", 0.05)
    second = F._build_cached(("فولاد.parquet", 1, 10), "1d", 0.05)
    assert first == second and len(calls) == 1

    # A refresh writes a new mtime/size; the next request must recompute.
    F._build_cached(("فولاد.parquet", 2, 10), "1d", 0.05)
    assert len(calls) == 2
    F._build_cached.cache_clear()


def test_screener_build_is_cached_per_store_signature(monkeypatch):
    """The features tab must not recompute 34 symbols on every request."""
    F._build_cached.cache_clear()
    calls = []

    def _fake_build(**kwargs):
        calls.append(kwargs)
        return ([{"symbol": "فولاد"}], [])

    monkeypatch.setattr(F.screener_mod, "build", _fake_build)
    first = F._build_cached(("فولاد.parquet", 1, 10), "1d", 0.05)
    second = F._build_cached(("فولاد.parquet", 1, 10), "1d", 0.05)
    assert first == second and len(calls) == 1

    # A refresh writes a new mtime/size; the next request must recompute.
    F._build_cached(("فولاد.parquet", 2, 10), "1d", 0.05)
    assert len(calls) == 2
    F._build_cached.cache_clear()
