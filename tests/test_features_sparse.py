"""Sparse/new symbols must not break the shared feature builder."""

from __future__ import annotations

import pandas as pd

from live import features


def _write(path, sessions):
    rows = []
    for i in range(sessions):
        day = pd.Timestamp("2026-01-01") + pd.Timedelta(days=i)
        for hh in ("09:00", "09:05"):
            rows.append({
                "DateTime": pd.Timestamp(f"{day.date()} {hh}"),
                "Open": 1000 + i, "High": 1010 + i, "Low": 990 + i,
                "Close": 1005 + i, "Volume": 100, "TradeCount": 2,
                "Symbol": path.stem,
            })
    pd.DataFrame(rows).to_parquet(path, index=False)


def test_sparse_symbol_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(features, "ROOT", tmp_path)
    (tmp_path / "final_5min").mkdir()
    _write(tmp_path / "final_5min" / "good.parquet", 25)
    _write(tmp_path / "final_5min" / "sparse.parquet", 3)

    out = features._daily_history(["good", "sparse"])
    assert list(out) == ["good"]
    assert len(out["good"]) >= features.MIN_HISTORY_SESSIONS
