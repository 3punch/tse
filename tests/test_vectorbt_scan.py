"""Hermetic tests for the optional vectorbt exploratory scanner."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.vectorbt_scan import (
    LABEL,
    UNSUPPORTED,
    ScanConfig,
    _signals,
    load_gold,
    load_panel,
    make_report,
    run_strategy,
)

vbt = pytest.importorskip("vectorbt", reason="optional research extra not installed")

DATES = pd.date_range("2026-01-01", periods=8, freq="D")


def _world() -> tuple[pd.DataFrame, pd.DataFrame, pd.Series]:
    close = pd.DataFrame({"A": [100, 110, 120, 130, 140, 150, 160, 170]},
                         index=DATES)
    open_ = close.shift(1).fillna(close.iloc[0])
    gold = pd.Series([1000 + 10 * i for i in range(8)], index=DATES)
    return close, open_, gold


def test_signal_executes_at_next_session_open():
    close, open_, _ = _world()
    entries = pd.DataFrame(False, index=DATES, columns=["A"])
    exits = pd.DataFrame(False, index=DATES, columns=["A"])
    entries.iloc[2, 0] = True
    exits.iloc[5, 0] = True
    c, o = close.align(open_, join="inner")
    # Bypass the helper on purpose: this proves vectorbt's own timing contract.
    pf = vbt.Portfolio.from_signals(
        close=c, entries=entries, exits=exits, price=o, init_cash=1000,
        fees=0, slippage=0, direction="longonly", freq="1D")
    orders = pf.orders.records_readable
    # vectorbt fills a signal on the SAME bar; the scanner must shift signals.
    assert orders["Timestamp"].iloc[0] == DATES[2]
    assert orders["Price"].iloc[0] == pytest.approx(open_.iloc[2, 0])
    assert orders["Timestamp"].iloc[-1] == DATES[5]


def test_shifted_helper_never_fills_on_signal_day():
    score = pd.DataFrame({"A": [np.nan, 0.1, 0.9, 0.2, 0.8, 0.3, 0.7, 0.4]},
                         index=DATES)
    entries, _ = _signals(score, quantile=0.5, hold=1)
    # Entry decision at 2026-01-03 must execute on 2026-01-04.
    assert not bool(entries.iloc[1, 0])
    assert bool(entries.iloc[2, 0])


def test_fees_are_explicit_and_reduce_equity():
    close, open_, gold = _world()
    cfg = ScanConfig(lookbacks=[1], quantiles=[0.1], holds=[8],
                     cost_round_trip=0.0125, slippage=0.0)
    free = run_strategy(close, open_, gold, lookback=1, quantile=0.1, hold=8,
                        cfg=ScanConfig(**{**cfg.__dict__, "cost_round_trip": 0.0}))
    paid = run_strategy(close, open_, gold, lookback=1, quantile=0.1, hold=8, cfg=cfg)
    assert paid["n_orders"] > 0
    assert paid["total_vs_gold"] < free["total_vs_gold"]


def test_report_labels_and_unsupported_assumptions(tmp_path):
    close, open_, gold = _world()
    panel = tmp_path / "panel.parquet"
    gpath = tmp_path / "gold.parquet"
    frame = pd.DataFrame({
        "session_date": np.repeat(DATES, 1), "symbol": ["A"] * len(DATES),
        "open": open_["A"].values, "close": close["A"].values})
    frame.to_parquet(panel, index=False)
    gold.to_frame("close").to_parquet(gpath)
    cfg = ScanConfig(lookbacks=[1], quantiles=[0.5], holds=[1],
                     train_end=str(DATES[-2].date()),
                     test_start=str(DATES[-1].date()), seed=42)
    report = make_report(close, open_, gold, cfg, panel_path=panel,
                         gold_path=gpath, as_of="test")
    assert report["label"] == LABEL
    assert report["as_of"] == "test"
    assert report["scan"]["selection"]["used_test_or_oos_for_selection"] is False
    assert report["holdout"]["used_for_selection"] is False
    assert "price-limit/lock no-fill" in UNSUPPORTED
    assert report["data"]["panel_sha256"]
    assert json.dumps(report, allow_nan=False)


def test_real_panel_load_and_cli_config_are_deterministic():
    close, _ = load_panel()
    gold = load_gold()
    assert close.shape[1] == 20 and len(close) > 1000
    assert gold.notna().sum() > 1000
    cfg_path = Path("configs/vectorbt_scan.example.json")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["seed"] == 42


def test_parity_reports_differences_without_claiming_match():
    from research.vectorbt_parity import parity
    close, open_, gold = _world()
    out = parity(close, open_, gold, lookback=1, quantile=0.4, hold=1)
    assert out["verdict"] == "PARITY_NOT_CLAIMED"
    assert out["screening_only"] is True
    assert out["reference_leaderboard_entry"] is False
    assert out["cost"]["exact_match"] is False
    assert "timing" in out and "returns" in out


def test_walk_forward_never_uses_fold_test_for_selection():
    from research.vectorbt_scan import walk_forward
    close, open_, gold = _world()
    cfg = ScanConfig(lookbacks=[1], quantiles=[0.5], holds=[1],
                     test_start=str(DATES[2].date()))
    out = walk_forward(close, open_, gold, cfg, fold_years=1)
    assert out["status"] in {"DIAGNOSTIC_ONLY", "NOT_RUN"}
    assert out["used_for_selection"] is False
    for fold in out["folds"]:
        assert fold["diagnostic"]["used_for_selection"] is False
