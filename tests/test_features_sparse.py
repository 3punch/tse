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


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(features, "ROOT", tmp_path)
    monkeypatch.setattr(features, "DAILY_CACHE",
                        tmp_path / "data" / "processed" / "cache.parquet")
    (tmp_path / "final_5min").mkdir(exist_ok=True)
    _write(tmp_path / "final_5min" / "good.parquet", 25)
    _write(tmp_path / "final_5min" / "sparse.parquet", 3)


def test_sparse_symbol_is_skipped(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    out = features._daily_history(["good", "sparse"])
    assert list(out) == ["good"]
    assert len(out["good"]) >= features.MIN_HISTORY_SESSIONS


def test_cache_write_failure_does_not_break_features(tmp_path, monkeypatch):
    """A read-only cache must degrade to recomputation, not to no features.

    The h3 path used to let an OSError from the cache write escape into
    scorer.score(), which then silently fell back to momentum even though the
    verified model and all history were present.
    """
    _setup(tmp_path, monkeypatch)

    def _readonly(*args, **kwargs):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(features, "_write_daily_cache", _readonly)
    out = features._daily_history(["good"])
    assert "good" in out
    assert len(out["good"]) >= features.MIN_HISTORY_SESSIONS


def test_daily_cache_reuses_file_versions(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    first = features._daily_history(["good"])
    assert features.DAILY_CACHE.exists()
    second = features._daily_history(["good"])
    pd.testing.assert_frame_equal(first["good"], second["good"])

    # Touching a source file invalidates the cache.
    p = tmp_path / "final_5min" / "good.parquet"
    p.write_bytes(p.read_bytes())
    third = features._daily_history(["good"])
    pd.testing.assert_frame_equal(first["good"], third["good"])
