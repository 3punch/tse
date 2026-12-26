"""The 5-minute research panel must follow the date-gated TSE session close."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def panel_mod():
    spec = importlib.util.spec_from_file_location(
        "build_panel_5m", ROOT / "scripts" / "build_panel_5m.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _series(times: list[str]) -> pd.Series:
    return pd.to_datetime(pd.Series(times))


def test_session_hours_cutoff_switches_on_8_dey(panel_mod):
    ts = _series([
        "2026-12-28 08:55", "2026-12-28 09:00", "2026-12-28 12:25",
        "2026-12-28 12:30", "2026-12-28 12:35", "2026-12-28 13:00",
        "2026-12-29 12:30", "2026-12-29 12:35", "2026-12-29 12:55",
        "2026-12-29 13:00", "2026-12-29 13:05",
    ])
    keep = panel_mod.in_continuous_session(ts)
    assert list(keep) == [
        False, True, True, True, False, False,     # 2026-12-28 closes at 12:30
        True, True, True, True, False,            # 2026-12-29 closes at 13:00
    ]


def test_stock_bars_keeps_last_half_hour_after_change_only(panel_mod, monkeypatch):
    calls = ["final_5min/فولاد.parquet"]
    df = pd.DataFrame({
        "DateTime": ["2026-12-28 12:20", "2026-12-28 12:45",
                     "2026-12-29 12:45", "2026-12-29 12:55",
                     "2026-12-29 13:05"],
        "Close": [100.0, 999.0, 200.0, 201.0, 888.0],
        "Volume": [10, 10, 10, 10, 10],
    })
    monkeypatch.setattr(panel_mod.glob, "glob", lambda pat: calls)
    monkeypatch.setattr(panel_mod.pd, "read_parquet", lambda *a, **k: df.copy())

    out = panel_mod.stock_bars()
    assert list(out["close"]) == [100.0, 200.0, 201.0]
    assert out["ts"].max() == pd.Timestamp("2026-12-29 12:55")
