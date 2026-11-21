"""Hermetic tests for the M10 coin-premium simulator."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from live.coin_premium import FINE_GOLD_G, GRAMS_PER_OZ, simulate


@pytest.fixture(scope="module")
def coin_frame():
    dates = pd.bdate_range("2022-01-01", periods=700)
    usd = 30000 * np.cumprod(1 + np.full(700, 0.0004))
    gold_usd = 1800 * np.cumprod(1 + np.full(700, 0.0003))
    intrinsic = gold_usd * usd * FINE_GOLD_G / GRAMS_PER_OZ
    bubble = 0.10 + 0.08 * np.sin(np.arange(700) / 9.0)
    coin = intrinsic * (1 + bubble)
    gold_irr = intrinsic * 1.02
    return pd.DataFrame({
        "timestamp": dates,
        "usd_irr_close": usd,
        "gold_ounce_usd_close": gold_usd,
        "gold_24k_irr_close": gold_irr,
        "coin_emami_irr_close": coin,
    })


def test_basic_shapes_and_labels(coin_frame):
    r = simulate(coin_frame)
    assert r["status"] == "research"
    assert r["verdict"] == "UNVALIDATED"
    assert r["decisions"] > 0
    assert r["evaluated_sessions"] >= r["decisions"] * 10
    assert np.isfinite(r["cagr_vs_gold"])
    assert r["max_drawdown"] <= 0


def test_start_uses_earlier_warmup(coin_frame):
    full = simulate(coin_frame)
    late = simulate(coin_frame, start="2024-01-01")
    assert late["start"] >= "2024-01-01"
    assert late["decisions"] < full["decisions"]


def test_costs_reduce_terminal(coin_frame):
    free = simulate(coin_frame, cost_rt=0.0)
    paid = simulate(coin_frame, cost_rt=0.0125)
    assert paid["switches"] > 0
    assert paid["terminal_gold_wealth"] <= free["terminal_gold_wealth"]


def test_timezone_aware_timestamps(coin_frame):
    aware = coin_frame.copy()
    aware["timestamp"] = aware["timestamp"].dt.tz_localize("UTC")
    r = simulate(aware, start="2024-01-01")
    assert r["start"] >= "2024-01-01"


def test_bad_inputs_raise(coin_frame):
    with pytest.raises(ValueError):
        simulate(coin_frame.drop(columns=["coin_emami_irr_close"]))
    with pytest.raises(ValueError):
        simulate(coin_frame, hold=0)
    with pytest.raises(ValueError):
        simulate(coin_frame, threshold=0)
