"""Ported TSETMC market tools: read-only, display-only, mocked HTTP."""

from __future__ import annotations

import pytest
import requests

from live import bourse


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    bourse._cache.clear()
    bourse._last_call[0] = 0.0
    monkeypatch.setattr(bourse.time, "sleep", lambda seconds: None)


def _flow_row(date=20261205, buy_v=1000, sell_v=400):
    return {
        "recDate": date, "buy_I_Volume": {"value": buy_v},
        "sell_I_Volume": {"value": sell_v},
        "buy_I_Value": {"value": buy_v * 100},
        "sell_I_Value": {"value": sell_v * 100},
        "buy_CountI": {"value": 10}, "sell_CountI": {"value": 5},
    }


def test_flow_shapes_history_and_estimated_values(monkeypatch):
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"clientType": [_flow_row()]}))
    out = bourse.flow("فولاد", days=2)
    assert out["ok"] and out["symbol"] == "فولاد"
    row = out["items"][0]
    assert row["date"] == "2026-12-05"
    assert row["real_net_volume"] == 600
    assert row["real_net_value"] == 60000
    assert row["real_net_value_estimated"] is False
    assert "score" not in str(out) and "signal" not in str(out)


def test_order_book_detects_buy_queue(monkeypatch):
    def _get(url, **kwargs):
        if "GetInstrumentInfo" in url:
            return _Response({"staticThreshold": {
                "psGelStaMax": 110, "psGelStaMin": 90}})
        return _Response({"bestLimits": [
            {"number": 1, "pMeDem": 110, "qTitMeDem": 5000, "zOrdMeDem": 12},
            {"number": 2, "pMeDem": 109, "qTitMeDem": 1000},
        ]})

    monkeypatch.setattr(bourse.requests, "get", _get)
    out = bourse.order_book("فولاد")
    assert out["ok"] and out["queue"] == "صف خرید"
    assert out["queue_volume"] == 5000
    assert len(out["bids"]) == 2 and not out["asks"]


def test_shareholders_are_sorted(monkeypatch):
    rows = [
        {"shareHolderName": "الف", "numberOfShares": 10, "perOfShares": 1.5},
        {"shareHolderName": "ب", "numberOfShares": 20, "perOfShares": 7.2},
    ]
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"shareholders": rows}))
    out = bourse.shareholders("فولاد", limit=2)
    assert out["items"][0]["name"] == "ب"
    assert out["top5_percent"] == 8.7


def test_screener_presets_and_market_status(monkeypatch):
    rows = [
        {"lva": "فولاد", "lvc": "فولاد", "pdv": 100, "py": 97, "ztt": 10,
         "qtj": 100, "qtc": 10000, "pMax": 100, "pMin": 90},
        {"lva": "وبملت", "lvc": "وبملت", "pdv": 50, "py": 51, "ztt": 8,
         "qtj": 50, "qtc": 2500, "pMax": 55, "pMin": 45},
        {"lva": "ضطلا", "lvc": "طلا", "pdv": 100, "py": 90, "ztt": 9,
         "qtj": 900, "qtc": 90000, "pMax": 110, "pMin": 80},
    ]
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"marketWatch": rows}))
    top = bourse.screener("gainers", limit=2)
    assert top["items"][0]["symbol"] == "فولاد"
    assert all(x["symbol"] != "ضطلا" for x in top["items"])
    assert bourse.screener("losers")["items"][0]["symbol"] == "وبملت"
    assert bourse.screener("buy_queue")["items"][0]["symbol"] == "فولاد"
    status = bourse.market_status()
    assert status["traded_symbols"] == 2 and status["gainers"] == 1


def test_timeout_degrades_without_raising(monkeypatch):
    def _raise(*args, **kwargs):
        raise requests.Timeout("slow upstream")

    monkeypatch.setattr(bourse.requests, "get", _raise)
    out = bourse.flow("فولاد")
    assert out["ok"] is False and out["items"] == []
    assert "Timeout" in out["error"]


def test_degraded_payload_keeps_the_traceback_off_the_page():
    """The UI prints `hint`; `detail` is for logs/API callers only."""
    exc = RuntimeError("HTTPSConnectionPool(host='cdn.tsetmc.com', port=443) failed")
    out = bourse._degraded("flow", exc)
    assert out["ok"] is False and out["items"] == []
    assert out["error"] == "RuntimeError"
    assert "cdn.tsetmc.com" not in out["hint"]
    assert "تلاش" in out["hint"]
    assert "cdn.tsetmc.com" in out["detail"]


def test_no_database_access(monkeypatch):
    def _no_db(*args, **kwargs):
        raise AssertionError("market tools must never touch the database")

    from live import db
    monkeypatch.setattr(db, "connect", _no_db)
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"clientType": [_flow_row()]}))
    assert bourse.flow("فولاد")["ok"] is True


def test_indicators_are_computed_locally(monkeypatch):
    rows = [{"dEven": 20260101 + i, "pClosing": 100 + i * 0.5,
             "qTotTran5J": 1000} for i in range(60)]
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"closingPriceDaily": rows}))
    out = bourse.indicators("فولاد")
    assert out["ok"] and len(out["items"]) == 60
    last = out["items"][-1]
    assert last["date"] is not None and last["sma20"] > 0
    assert 0 <= last["rsi14"] <= 100
    assert last["bb_upper"] > last["close"] > last["bb_lower"]
    assert "signal" not in str(out).lower()


def test_index_history(monkeypatch):
    def _get(url, **kwargs):
        if "GetIndexB1LastAll" in url:
            return _Response({"indexB1": [
                {"lVal30": "شاخص کل بورس", "insCode": "123"},
                {"lVal30": "شاخص فرابورس", "insCode": "456"}]})
        return _Response({"indexB2": [
            {"dEven": 20261204, "xNivInuClMresIbs": 100,
             "xNivInuPbMresIbs": 99, "xNivInuPhMresIbs": 101},
            {"dEven": 20261205, "xNivInuClMresIbs": 102,
             "xNivInuPbMresIbs": 101, "xNivInuPhMresIbs": 103}]})

    monkeypatch.setattr(bourse.requests, "get", _get)
    out = bourse.index_history(days=10)
    assert out["ok"] and out["name"] == "شاخص کل بورس"
    assert [i["close"] for i in out["items"]] == [100, 102]


def test_supervisor_messages_and_states(monkeypatch):
    def _get(url, **kwargs):
        if "GetMsgByInsCode" in url:
            return _Response({"msg": [{"dEven": 20261205,
                                       "tseTitle": "اطلاعیه", "tseDesc": "متن"}]})
        return _Response({"instrumentState": [{"dEven": 20261204,
                                               "cEtavalTitle": "مجاز", "cEtaval": "A"}]})

    monkeypatch.setattr(bourse.requests, "get", _get)
    out = bourse.supervisor("فولاد")
    assert out["ok"] and out["messages"][0]["title"] == "اطلاعیه"
    assert out["states"][0]["state"] == "مجاز"


def test_endpoints_and_validation(monkeypatch):
    from fastapi.testclient import TestClient
    from live import api

    monkeypatch.setattr(bourse, "flow", lambda symbol, days=5: {
        "ok": True, "view": "flow", "symbol": symbol, "items": []})
    monkeypatch.setattr(bourse, "market_status", lambda: {
        "ok": True, "view": "market_status"})
    monkeypatch.setattr(bourse, "screener", lambda preset="gainers", limit=10: {
        "ok": True, "view": "screener", "preset": preset, "items": []})
    monkeypatch.setattr(bourse, "indicators", lambda symbol, days=90: {
        "ok": True, "view": "indicators", "items": []})
    monkeypatch.setattr(bourse, "index_history", lambda days=120: {
        "ok": True, "view": "index_history", "items": []})
    monkeypatch.setattr(bourse, "supervisor", lambda symbol, limit=5: {
        "ok": True, "view": "supervisor", "messages": [], "states": []})
    client = TestClient(api.app)          # no lifespan

    assert client.get("/api/bourse/flow", params={"symbol": "فولاد"}).status_code == 200
    assert client.get("/api/bourse/flow", params={"symbol": "نماد-بد"} ).status_code == 422
    assert client.get("/api/bourse/status").status_code == 200
    assert client.get("/api/bourse/screener", params={"preset": "nope"}).status_code == 422
    assert client.get("/api/bourse/indicators", params={"symbol": "فولاد"}).status_code == 200
    assert client.get("/api/bourse/indicators", params={"symbol": "bad"}).status_code == 422
    assert client.get("/api/bourse/index").status_code == 200
    assert client.get("/api/bourse/supervisor", params={"symbol": "فولاد"}).status_code == 200


def test_heatmap_weights_by_absolute_index_effect(monkeypatch):
    rows = [
        {"symbol": "فولاد", "name": "فولاد مبارکه", "last": 100, "change_pct": 2.4,
         "effect_on_index": 60.0, "value": 10_000, "trades": 10},
        {"symbol": "کاوه", "name": "فولاد کاوه", "last": 80, "change_pct": -1.2,
         "effect_on_index": -40.0, "value": 5_000, "trades": 8},
    ]
    monkeypatch.setattr(bourse, "_watch_rows", lambda: rows)
    out = bourse.heatmap()
    assert out["ok"] and out["view"] == "heatmap"
    items = {x["symbol"]: x for x in out["items"]}
    assert items["فولاد"]["weight_pct"] == 60.0
    assert items["کاوه"]["weight_pct"] == 40.0
    assert items["فولاد"]["change_pct"] > 0 > items["کاوه"]["change_pct"]
    assert "score" not in str(out) and "signal" not in str(out)


def test_heatmap_uses_price_and_daily_value_when_trade_count_is_zero(monkeypatch):
    """After the session TSETMC resets ztt/qtj/qtc but keeps pdv/py/ztd."""
    rows = [
        {"symbol": "فولاد", "name": "فولاد", "last": 5950,
         "change_pct": 1.54, "effect_on_index": None,
         "value": 1_935_000_000_000, "trades": 0},
        {"symbol": "وبملت", "name": "بانک ملت", "last": 1965,
         "change_pct": 2.13, "effect_on_index": None,
         "value": 3_382_000_000_000, "trades": 0},
    ]
    monkeypatch.setattr(bourse, "_watch_rows", lambda: rows)
    out = bourse.heatmap()
    assert out["ok"] and len(out["items"]) == 2
    items = {x["symbol"]: x for x in out["items"]}
    assert items["فولاد"]["last"] == 5950
    assert items["فولاد"]["change_pct"] == 1.54
    assert items["وبملت"]["value"] == 3_382_000_000_000
    assert items["وبملت"]["weight_pct"] > items["فولاد"]["weight_pct"]


def test_watch_rows_keep_price_when_trade_count_is_zero(monkeypatch):
    """TSETMC resets ztt/qtj/qtc after the session but keeps pdv/py/ztd."""
    raw = [{"lva": "فولاد", "lvc": "فولاد", "pdv": 5950, "py": 5860,
            "ztt": 0, "qtj": 0, "qtc": 0, "ztd": 1_935_000_000_000,
            "pMax": 6150, "pMin": 5570}]
    monkeypatch.setattr(bourse.requests, "get",
                        lambda *a, **k: _Response({"marketWatch": raw}))
    rows = bourse._watch_rows()
    assert len(rows) == 1
    r = rows[0]
    assert r["last"] == 5950 and r["change_pct"] == 1.54
    assert r["value"] == 1_935_000_000_000 and r["trades"] == 0
