"""Backtest must not cheat: next-session entry, no overlap, costs applied."""

from __future__ import annotations

import pandas as pd

from live import arbitrage_backtest as B


def _series():
    idx = pd.date_range("2024-01-01", periods=110, freq="D")
    gold = pd.Series(100.0, index=idx)
    etf = pd.Series(100.0, index=idx)
    etf.iloc[70:75] = 80.0
    return pd.DataFrame({"etf": etf, "gold": gold})


def test_signal_enters_next_day_and_applies_costs():
    out = B.run_backtest(_series(), z_window=30, entry_z=2, horizon=10,
                         cost_pct=2.5)
    assert out["summary"]["trades"] == 1
    t = out["trades"][0]
    assert t["signal_date"] < t["entry_date"], "entry must be after the signal"
    assert t["entry_date"] == "2024-03-12"   # day 70 signal -> day 71 entry
    assert t["exit_date"] == "2024-03-22"
    assert t["gross_pct"] == 25.0
    assert t["net_pct"] == 22.5
    assert out["summary"]["verdict"] == "not_enough_evidence"


def test_non_overlapping_rule_keeps_only_one_trade():
    out = B.run_backtest(_series(), z_window=30, entry_z=2, horizon=10,
                         cost_pct=2.5)
    assert len(out["trades"]) == 1


def test_flat_series_has_no_trade():
    idx = pd.date_range("2024-01-01", periods=80, freq="D")
    df = pd.DataFrame({"etf": 100.0, "gold": 100.0}, index=idx)
    out = B.run_backtest(df, z_window=30, entry_z=2, horizon=5)
    assert out["summary"]["trades"] == 0
    assert out["summary"]["verdict"] == "not_enough_evidence"


def test_thin_positive_mean_is_not_called_a_win():
    idx = pd.date_range("2024-01-01", periods=120, freq="D")
    gold = pd.Series(100.0, index=idx)
    etf = pd.Series(100.0, index=idx)
    etf.iloc[70:75] = 99.0  # only 1% gross, below costs
    out = B.run_backtest(pd.DataFrame({"etf": etf, "gold": gold}),
                         z_window=30, entry_z=2, horizon=10, cost_pct=2.5)
    assert out["summary"]["net_mean_pct"] < 0
    assert out["summary"]["verdict"] == "not_enough_evidence"
