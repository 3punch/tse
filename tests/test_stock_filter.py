"""Explicit stock filter: sector, price and growth — no score, no advice."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, stock_filter as SF


def _rows() -> list[dict]:
    return [
        {"symbol": "فولاد", "name": "فولاد مبارکه", "sector": "فلزات اساسی",
         "price": 1500.0, "change_pct": 5.2, "ret_5": 9.0, "ret_20": 21.0,
         "value": 2e10, "as_of": "2026-12-15", "halted": False, "data_stale": False},
        {"symbol": "کچاد", "name": "چادرملو", "sector": "استخراج کانه های فلزی",
         "price": 4250.0, "change_pct": 4.9, "ret_5": 6.2, "ret_20": 18.0,
         "value": 1e10, "as_of": "2026-12-15", "halted": False, "data_stale": False},
        {"symbol": "بپاس", "name": "بیمه پاسارگاد", "sector": "بیمه و صندوق بازنشستگی به جز تأمین اجتماعی",
         "price": 16750.0, "change_pct": -1.5, "ret_5": 15.7, "ret_20": 33.6,
         "value": 5e9, "as_of": "2026-12-15", "halted": True, "data_stale": True},
        {"symbol": "بدون_قیمت", "name": "—", "sector": "فلزات اساسی",
         "price": None, "change_pct": None, "ret_5": None, "ret_20": None,
         "value": None, "as_of": None, "halted": False, "data_stale": False},
        {"symbol": "داده_ناکافی", "name": "—", "sector": "فلزات اساسی",
         "price": 800.0, "change_pct": None, "ret_5": None, "ret_20": None,
         "value": 1e8, "as_of": "2026-12-15", "halted": False, "data_stale": False},
    ]


def test_parse_controls_validates_every_choice():
    c = SF.parse_controls(window="5d", direction="above", growth_pct="5",
                          price_min="100", price_max="5000")
    assert c["window"] == "5d" and c["growth_pct"] == 5.0
    assert c["price_min"] == 100.0 and c["price_max"] == 5000.0
    assert c["watchlist"] is None

    with pytest.raises(ValueError):
        SF.parse_controls(window="99d")
    with pytest.raises(ValueError):
        SF.parse_controls(direction="sideways")
    with pytest.raises(ValueError):
        SF.parse_controls(sector="صنعت ناموجود")
    with pytest.raises(ValueError):
        SF.parse_controls(growth_pct="abc")
    with pytest.raises(ValueError):
        SF.parse_controls(price_min="5000", price_max="100")


def test_sector_and_growth_are_explicit_and_exclusions_are_counted():
    rows = _rows()
    out = SF.apply_filters(rows, SF.parse_controls(
        sector="فلزات اساسی", window="1d", direction="above", growth_pct="5"))
    assert [r["symbol"] for r in out["items"]] == ["فولاد"]
    assert out["counts"]["universe"] == 5
    assert out["counts"]["no_quote"] == 1
    assert out["counts"]["excluded_no_growth"] == 1

    five = SF.apply_filters(rows, SF.parse_controls(
        window="5d", direction="above", growth_pct="10"))
    assert [r["symbol"] for r in five["items"]] == ["بپاس"]


def test_price_range_watchlist_and_halted_exclusion():
    rows = _rows()
    priced = SF.apply_filters(rows, SF.parse_controls(price_min="1000", price_max="5000"))
    assert {r["symbol"] for r in priced["items"]} == {"فولاد", "کچاد"}

    halted = SF.apply_filters(rows, SF.parse_controls(exclude_halted=True))
    assert "بپاس" not in {r["symbol"] for r in halted["items"]}
    assert halted["counts"]["excluded_halted"] == 1

    watched = SF.apply_filters(rows, SF.parse_controls(watchlist="کچاد، بپاس"))
    assert {r["symbol"] for r in watched["items"]} == {"کچاد", "بپاس"}


def test_sorting_has_no_composite_score():
    rows = _rows()
    out = SF.apply_filters(rows, SF.parse_controls(sort="price", descending=False))
    assert [r["symbol"] for r in out["items"]] == ["داده_ناکافی", "فولاد", "کچاد", "بپاس"]
    assert all("score" not in r for r in out["items"])


def test_filter_route_and_csv_export(tmp_path, monkeypatch):
    from live import api_features as AF, config
    from live import db

    path = tmp_path / "paper.db"
    db.init(path)
    real_connect = db.connect
    monkeypatch.setattr(SF.db, "connect", lambda: real_connect(path))
    with real_connect(path) as con:
        con.execute("INSERT INTO instruments (ins_code,symbol) VALUES (?,?)",
                    (config.INS_CODES["فولاد"], "فولاد"))
        con.execute("INSERT INTO quotes (ins_code,d_even,h_even,last,ref,value,volume,trade_count) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (config.INS_CODES["فولاد"], 20261215, 1, 105.0, 100.0, 2e10, 1000.0, 12))
    monkeypatch.setattr(AF, "_build_rows", lambda tf: (
        [{"symbol": "فولاد", "ret_5": 0.09, "ret_20": 0.21}], []))

    c = TestClient(api.app)
    r = c.get("/api/filter", params={"window": "5d", "direction": "above", "growth_pct": 5})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] and d["sectors"] and len(d["windows"]) == 3
    assert d["counts"]["universe"] == 1
    assert d["counts"]["matched"] == 1
    assert d["items"][0]["symbol"] == "فولاد"
    assert d["items"][0]["ret_5"] == 9.0
    assert "score" not in d["items"][0]
    assert "فیلتر" in d["notice"]

    assert c.get("/api/filter", params={"sector": "ناشناس"}).status_code == 422
    assert c.get("/api/filter", params={"growth_pct": "xyz"}).status_code == 422

    csv = c.get("/api/export/filter.csv", params={"window": "1d"})
    assert csv.status_code == 200 and csv.text.startswith("\ufeff")
    assert "نماد" in csv.text and "صنعت" in csv.text
