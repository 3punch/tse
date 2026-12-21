"""5-minute candles for the short chart ranges."""

from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from live import api


def _bars(tmp_path):
    rows = []
    for day, hour, minute, close in [
        (10, 10, 0, 100), (13, 10, 0, 101), (14, 10, 0, 102),
        (14, 10, 5, 103), (14, 10, 10, 104),
    ]:
        ts = pd.Timestamp(2026, 12, day, hour, minute)
        rows.append({"DateTime": ts, "Open": close - 1, "High": close + 1,
                     "Low": close - 2, "Close": close, "Volume": close * 10,
                     "TradeCount": close, "Symbol": "فولاد"})
    df = pd.DataFrame(rows)
    df.to_parquet(tmp_path / "فولاد.parquet", index=False)


def test_intraday_windows_and_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BARS_DIR", tmp_path)
    _bars(tmp_path)
    client = TestClient(api.app)

    one_hour = client.get("/api/intraday/فولاد?window=1h").json()
    one_day = client.get("/api/intraday/فولاد?window=1d").json()
    one_week = client.get("/api/intraday/فولاد?window=1w").json()
    assert one_hour["ok"] and len(one_hour["candles"]) == 3
    assert len(one_day["candles"]) == 3
    assert len(one_week["candles"]) == 5
    assert one_week["candles"][-1]["px"] == 104
    assert one_week["candles"][-1]["time"] > one_week["candles"][0]["time"]
    assert one_week["as_of"].startswith("2026-12-14T10:10")

    assert client.get("/api/intraday/فولاد?window=2d").status_code == 422
    assert client.get("/api/intraday/nope?window=1d").status_code == 404


def test_intraday_missing_file_is_honest(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BARS_DIR", tmp_path)
    d = TestClient(api.app).get("/api/intraday/فولاد?window=1h").json()
    assert d["ok"] is True and d["candles"] == [] and d["as_of"] is None


def test_intraday_1d_excludes_prior_session_closing_bar_and_handles_nan_vol(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(api, "BARS_DIR", tmp_path)
    rows = [
        {"DateTime": pd.Timestamp(2026, 12, 13, 12, 30),
         "Open": 99, "High": 100, "Low": 98, "Close": 99,
         "Volume": 100.0, "TradeCount": 1, "Symbol": "فولاد"},
        {"DateTime": pd.Timestamp(2026, 12, 14, 9, 0),
         "Open": 100, "High": 101, "Low": 99, "Close": 100,
         "Volume": float("nan"), "TradeCount": 1, "Symbol": "فولاد"},
        {"DateTime": pd.Timestamp(2026, 12, 14, 12, 25),
         "Open": 101, "High": 102, "Low": 100, "Close": 102,
         "Volume": 200.0, "TradeCount": 2, "Symbol": "فولاد"},
    ]
    pd.DataFrame(rows).to_parquet(tmp_path / "فولاد.parquet", index=False)
    d = TestClient(api.app).get("/api/intraday/فولاد?window=1d").json()
    assert [c["date"] for c in d["candles"]] == [
        "2026-12-14 09:00", "2026-12-14 12:25"
    ]
    assert d["candles"][0]["volume"] == 0


def test_intraday_chart_js_formats_tooltip_dates_and_svg_fallback():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    js = (root / "live" / "static" / "app.js").read_text(encoding="utf-8")
    assert "dateByTime" in js
    assert "const d = short ? S.intraday : S.detail;" in js
    assert "_intradaySeq" in js

    html = (root / "live" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'class="chart-overlays"' in html

    css = (root / "live" / "static" / "dashboard.css").read_text(encoding="utf-8")
    assert ".controls label.chk" in css
    assert "flex-direction: row" in css


def test_intraday_1h_includes_prewarmed_sma_bb_and_handles_afterhours_bar(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(api, "BARS_DIR", tmp_path)
    base = pd.Timestamp(2026, 12, 14, 9, 0)
    rows = []
    for i in range(25):
        ts = base + pd.Timedelta(minutes=5 * i)
        px = 1000.0 + i * 2
        rows.append({"DateTime": ts, "Open": px, "High": px + 3,
                     "Low": px - 3, "Close": px + 1, "Volume": 500.0,
                     "TradeCount": 5, "Symbol": "فولاد"})
    # Isolated after-hours negotiated trade 5 hours later
    rows.append({"DateTime": pd.Timestamp(2026, 12, 14, 17, 0),
                 "Open": 1060.0, "High": 1060.0, "Low": 1060.0, "Close": 1060.0,
                 "Volume": 10.0, "TradeCount": 1, "Symbol": "فولاد"})
    pd.DataFrame(rows).to_parquet(tmp_path / "فولاد.parquet", index=False)

    d = TestClient(api.app).get("/api/intraday/فولاد?window=1h").json()
    assert len(d["candles"]) == 12
    assert "sma20" in d["candles"][-1]
    assert "bb_upper" in d["candles"][-1]
    assert "bb_lower" in d["candles"][-1]
    assert d["candles"][-1]["bb_upper"] > d["candles"][-1]["sma20"] > d["candles"][-1]["bb_lower"]


