"""Arbitrage screening: gap, liquidity, freshness and execution feasibility."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live import arbitrage as A

TZ = A.TZ
NOW = datetime(2026, 12, 12, 11, 50, tzinfo=TZ)


def _snapshot(**over):
    data = {
        "as_of": NOW.isoformat(),
        "etfs": [{
            "symbol": "عیار", "name": "صندوق طلای عیار",
            "market_price": 1_030_000, "nav": 1_000_000,
            "volume_irr": 25_000_000_000, "cost_pct": 0.6,
        }],
        "gold": {
            "ime_certificate_price": 140_000_000,
            "free_market_18k": 100_000_000,
            "ime_volume_irr": 25_000_000_000,
            "fee_pct": 0.5, "spread_pct": 2.0, "tax_pct": 0.0,
        },
    }
    data.update(over)
    return data


def _write(tmp_path: Path, data: dict) -> Path:
    p = tmp_path / "arb.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_etf_premium_passes_and_carries_short_selling_flag(tmp_path):
    out = A.scan(_write(tmp_path, _snapshot()), now=NOW)
    row = next(x for x in out["items"] if x["strategy"] == "ETF_NAV")
    assert row["opportunity"] is True
    assert row["direction"] == "SELL_UNDERLYING"
    assert row["gap_percent"] == pytest.approx(3.0)
    assert row["net_profit_percent"] == pytest.approx(2.4)
    assert "SHORT_SELLING_LIMITED" in row["risk_flags"]
    assert "PRICE_LIMIT_RISK" in row["risk_flags"]


def test_etf_discount_is_buy_but_low_volume_blocks_it(tmp_path):
    data = _snapshot()
    data["etfs"][0]["market_price"] = 960_000
    data["etfs"][0]["volume_irr"] = 5_000_000_000
    out = A.scan(_write(tmp_path, data), now=NOW)
    row = next(x for x in out["items"] if x["strategy"] == "ETF_NAV")
    assert row["direction"] == "BUY_UNDERLYING"
    assert row["opportunity"] is False
    assert "LOW_LIQUIDITY" in row["risk_flags"]


def test_stale_snapshot_invalidates_every_opportunity(tmp_path):
    out = A.scan(_write(tmp_path, _snapshot()),
                 now=NOW + timedelta(minutes=6))
    assert out["data_status"]["stale"] is True
    assert all(x["opportunity"] is False for x in out["items"])
    assert all("STALE_DATA" in x["risk_flags"] for x in out["items"])


def test_gold_net_profit_uses_purity_and_costs(tmp_path):
    out = A.scan(_write(tmp_path, _snapshot()), now=NOW)
    row = next(x for x in out["items"] if x["strategy"] == "GOLD")
    # free 18k 100m -> 995 fair 132.6667m; IME 140m -> 5.53% gap; costs 2.5%
    assert row["fair_value"] == pytest.approx(132_666_666.67, rel=1e-4)
    assert row["gap_percent"] == pytest.approx(5.5276, rel=1e-3)
    assert row["net_profit_percent"] == pytest.approx(3.0276, rel=1e-3)
    assert row["opportunity"] is True


def test_missing_file_returns_data_unavailable_not_fake_rows(tmp_path):
    out = A.scan(tmp_path / "missing.json", now=NOW)
    assert out["ready"] is False and out["items"] == []
    assert set(out["data_status"]["missing"]) == {"etf_nav", "ime_gold"}


def test_gold_only_snapshot_is_screened_and_etf_reported_missing(tmp_path):
    data = _snapshot()
    data.pop("etfs")
    out = A.scan(_write(tmp_path, data), now=NOW)
    assert out["data_status"]["missing"] == ["etf_nav"]
    assert [x["strategy"] for x in out["items"]] == ["GOLD"]


def test_api_route_is_read_only_and_returns_scan(tmp_path, monkeypatch):
    from live.api_arbitrage import router

    path = _write(tmp_path, _snapshot())
    monkeypatch.setattr(A, "INPUT_PATH", path)
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/arbitrage/scan")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["summary"]["screened"] == 2
    assert "سفارش" in body["notice"]
    assert all("buy_order" not in json.dumps(x) for x in body["items"])
