"""Signal log: append-only, duplicate-safe and readable by the API."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from live import arbitrage_log as L

NOW = datetime(2026, 12, 12, 12, 30, tzinfo=L.TZ)


def _scan(**over):
    data = {
        "ok": True,
        "ready": True,
        "generated_at": "2026-12-12T12:30:00+03:30",
        "summary": {"opportunities": 1, "screened": 2, "stale": False},
        "data_status": {"missing": [], "stale": False},
        "items": [{"strategy": "ETF_NAV", "instrument": "عیار",
                   "opportunity": True}],
    }
    data.update(over)
    return data


def test_identical_scan_is_not_duplicated(tmp_path):
    p = tmp_path / "signals.jsonl"
    a = L.append(_scan(), p, now=NOW)
    b = L.append(_scan(), p, now=NOW)
    assert a["appended"] is True and b["appended"] is False
    assert len(p.read_text(encoding="utf-8").splitlines()) == 1


def test_changed_scan_is_appended_and_recent_is_newest_first(tmp_path):
    p = tmp_path / "signals.jsonl"
    L.append(_scan(), p, now=NOW)
    L.append(_scan(generated_at="2026-12-12T12:31:00+03:30"), p, now=NOW)
    rows = L.recent(p, limit=10)
    assert len(rows) == 2
    assert rows[0]["generated_at"] == "2026-12-12T12:31:00+03:30"


def test_corrupt_line_is_skipped_not_fatal(tmp_path):
    p = tmp_path / "signals.jsonl"
    L.append(_scan(), p, now=NOW)
    with p.open("a", encoding="utf-8") as fh:
        fh.write("{broken\n")
    assert len(L.recent(p)) == 1


def test_api_signals_route_reads_log(tmp_path, monkeypatch):
    from live.api_arbitrage import router

    p = tmp_path / "signals.jsonl"
    L.append(_scan(), p, now=NOW)
    monkeypatch.setattr(L, "LOG_PATH", p)
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/arbitrage/signals?limit=5")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and len(body["items"]) == 1
    assert "سفارش" in body["notice"]
