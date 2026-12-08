"""Structured corporate actions: read-only, idempotent, exportable."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from live import api, corporate, db


@pytest.fixture
def action_db(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_connect = db.connect
    db.init(path)
    monkeypatch.setattr(corporate.db, "connect", lambda: real_connect(path))
    raw = {"priceAdjust": [
        {"insCode": 1, "dEven": 20260803, "pClosing": 2549.0,
         "pClosingNotAdjusted": 2604.0, "corporateTypeCode": None},
        {"insCode": 1, "dEven": 20250804, "pClosing": 2580.0,
         "pClosingNotAdjusted": 2860.0, "corporateTypeCode": None},
    ]}
    monkeypatch.setattr(corporate.bourse, "_get", lambda path, params=None: raw)
    return path


def test_sync_is_idempotent_and_ratio_is_exact(action_db):
    first = corporate.sync(["فولاد"])
    assert first["ok"] and first["fetched"] == 2 and first["inserted"] == 2
    second = corporate.sync(["فولاد"])
    assert second["inserted"] == 0
    rows = corporate.load("فولاد")["items"]
    assert len(rows) == 2
    newest = next(r for r in rows if r["d_even"] == 20260803)
    assert abs(newest["ratio"] - 2549 / 2604) < 1e-9


def test_ratio_near_and_reports(action_db):
    corporate.sync(["فولاد"])
    assert corporate.ratio_near("فولاد", 20260803) is not None
    assert corporate.ratio_near("فولاد", 20200101) is None
    out = corporate.load()
    assert out["ok"] and out["items"]


def test_export_endpoint(action_db):
    corporate.sync(["فولاد"])
    client = TestClient(api.app)
    r = client.get("/api/export/corporate_actions.csv", params={"symbol": "فولاد"})
    assert r.status_code == 200 and r.text.startswith("\ufeff")
    assert "2549" in r.text
