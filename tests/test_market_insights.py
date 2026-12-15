"""Tests for sector peer P/E comps, cross-asset comparison, and 5-axis snapshot."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from live import api
from live import api_features as AF
from live import db
from live import fundamentals as F
from live import market_insights as MI


def _seed_db(path: Path) -> None:
    db.init(path)
    con = db.connect(path)
    try:
        for idx, sym in enumerate(["فولاد", "فملی", "عیار"], start=1):
            ins = f"1000{idx}"
            con.execute(
                "INSERT OR REPLACE INTO instruments(ins_code, symbol, name) VALUES (?,?,?)",
                (ins, sym, sym),
            )
            base = 5000.0 if sym != "عیار" else 20000.0
            for d in range(1, 31):
                d_even = 20261100 + d
                close = base * (1.0 + 0.005 * d)
                ref = base * (1.0 + 0.005 * (d - 1))
                con.execute(
                    "INSERT INTO bars_daily(ins_code, d_even, open, high, low, close, ref, volume, value, trade_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (ins, d_even, close, close * 1.01, close * 0.99, close, ref, 100000 + d * 1000, close * 100000, 50),
                )
        con.commit()
    finally:
        con.close()


def test_fundamentals_computes_sector_peer_median_and_relative_pct(tmp_path, monkeypatch):
    cache = tmp_path / "fundamentals.json"
    monkeypatch.setattr(F, "CACHE_FILE", cache)
    monkeypatch.setattr(F, "_sector_map", lambda: {"فولاد": "فلزات اساسی", "فملی": "فلزات اساسی"})
    monkeypatch.setattr(F, "_latest_close", lambda s: (6000.0, "2026-12-08") if s == "فولاد" else (9000.0, "2026-12-08"))
    monkeypatch.setattr(F, "_history_closes", lambda s, limit=250: [5000.0 + i * 50 for i in range(40)])

    def fake_search(sym, days):
        return [{
            "Symbol": sym,
            "Title": "گزارش پیش بینی درآمد هر سهم",
            "PublishDateTime": "1405/09/20 10:00:00",
            "Url": "/Reports/Decision.aspx?LetterSerial=1",
        }]

    monkeypatch.setattr(F, "_search", fake_search)
    monkeypatch.setattr(F, "_detail", lambda url: {
        "ok": True, "text": "سود خالص هر سهم پس از کسر مالیات 1,000 ریال",
    })

    out = F.fetch(symbols=["فولاد", "فملی"], days=400)
    assert len(out["sector_peers"]) == 1
    assert out["sector_peers"][0]["median_pe"] == 7.5
    rows = {r["symbol"]: r for r in out["items"]}
    assert rows["فولاد"]["sector"] == "فلزات اساسی"
    assert rows["فولاد"]["sector_median_pe"] == 7.5
    assert rows["فولاد"]["vs_sector_pe_pct"] == -20.0
    assert rows["فملی"]["vs_sector_pe_pct"] == 20.0
    assert rows["فولاد"]["pe_hist_rank_pct"] is not None


def test_cross_asset_and_snapshot_endpoints_on_temp_db(tmp_path, monkeypatch):
    p = tmp_path / "paper.db"
    _seed_db(p)
    monkeypatch.setattr(AF, "_breadth_conn", lambda: db.connect(p))
    monkeypatch.setattr(db, "connect", lambda path=None: sqlite3.connect(p, timeout=30) if path is None else sqlite3.connect(path, timeout=30))
    # sqlite row_factory
    def _conn(path=None):
        c = sqlite3.connect(p if path is None else path, timeout=30)
        c.row_factory = sqlite3.Row
        return c
    monkeypatch.setattr(db, "connect", _conn)
    monkeypatch.setattr(AF, "_breadth_conn", _conn)
    monkeypatch.setattr(F, "CACHE_FILE", tmp_path / "missing.json")

    c = TestClient(api.app)
    r_ca = c.get("/api/market/cross-asset?sessions=30")
    assert r_ca.status_code == 200
    body = r_ca.json()
    assert body["ok"] is True
    assert body["sessions"] > 10
    keys = {s["key"] for s in body["series"]}
    assert {"composite", "gold_etf"}.issubset(keys)
    for s in body["series"]:
        first = next(v for v in s["values"] if v is not None)
        assert first == 100.0

    r_sn = c.get("/api/market/snapshot/فولاد")
    assert r_sn.status_code == 200
    sn = r_sn.json()
    assert sn["ok"] is True and sn["symbol"] == "فولاد"
    assert len(sn["axes"]) == 5
    assert [a["key"] for a in sn["axes"]] == [
        "liquidity", "data_health", "valuation", "momentum_breadth", "stability"]


def test_snapshot_honestly_leaves_valuation_none_without_eps(tmp_path, monkeypatch):
    p = tmp_path / "paper.db"
    _seed_db(p)

    def _conn(path=None):
        c = sqlite3.connect(p if path is None else path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    monkeypatch.setattr(db, "connect", _conn)
    monkeypatch.setattr(F, "CACHE_FILE", tmp_path / "missing.json")
    out = MI.symbol_snapshot("فولاد")
    assert out["ok"] is True
    val_axis = next(a for a in out["axes"] if a["key"] == "valuation")
    assert val_axis["score"] is None
    assert "EPS" in val_axis["detail"]

    cache = tmp_path / "fund.json"
    cache.write_text(json.dumps({"فولاد": {"eps": 1000.0}}), encoding="utf-8")
    monkeypatch.setattr(F, "CACHE_FILE", cache)
    out2 = MI.symbol_snapshot("فولاد")
    val_axis2 = next(a for a in out2["axes"] if a["key"] == "valuation")
    assert val_axis2["score"] is not None
