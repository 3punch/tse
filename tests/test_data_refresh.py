"""Continuous refresh must keep TGJU, daily bars and 5-minute bars current."""

from __future__ import annotations

import pandas as pd

from live import data_refresh as DR


def test_tgju_refresh_writes_runtime_cache(tmp_path, monkeypatch):
    target = tmp_path / "tgju"
    monkeypatch.setattr(DR, "_tgju_dir", lambda: tmp_path / "source")
    monkeypatch.setattr(DR, "_runtime_tgju_dir", lambda: target)

    def fake(key):
        return pd.DataFrame({"close": [100.0, 101.0]},
                            index=pd.Index([pd.Timestamp("2026-12-21"),
                                            pd.Timestamp("2026-12-22")], name="date"))

    out = DR.refresh_tgju(keys=("geram18",), fetch=fake)
    assert out["ok"] and out["updated"][0]["last"] == "2026-12-22"
    df = pd.read_parquet(target / "geram18.parquet")
    assert len(df) == 2 and str(df.index.max())[:10] == "2026-12-22"


def test_refresh_cycle_is_isolated_per_source():
    calls = []

    def tgju():
        calls.append("tgju")
        return pd.DataFrame({"close": [1.0]},
                            index=pd.Index([pd.Timestamp("2026-12-22")], name="date"))

    def daily():
        calls.append("daily")
        raise RuntimeError("offline")

    def bars5():
        calls.append("bars5")
        return {"ok": False, "error": "bad"}

    out = DR.cycle(tgju=lambda key: tgju(), daily=daily, bars5=bars5)
    assert len(calls) == len(DR.TGJU_KEYS) + 2
    assert set(calls) == {"tgju", "daily", "bars5"}
    assert out["tgju"]["ok"] is True
    assert out["daily"]["ok"] is False
    assert out["bars5"]["ok"] is False
