"""Hermetic tests for the pre-registered gold-trend simulator."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from live.gold_trend import simulate


@pytest.fixture(scope="module")
def trending_gold():
    dates = pd.bdate_range("2021-01-01", periods=400)
    prices = list(100 * np.cumprod(1 + np.full(150, 0.002)))
    prices += list(prices[-1] * np.cumprod(1 + np.full(100, -0.003)))
    prices += list(prices[-1] * np.cumprod(1 + np.full(150, 0.002)))
    s = pd.Series(prices, index=dates, name="gold")
    return s


def test_warmup_stays_in_gold(trending_gold):
    r = simulate(trending_gold, lookback=20, cost_rt=0.0)
    assert r["sessions"] == len(trending_gold) - 1
    assert r["terminal_gold_wealth"] > 0
    assert r["status"] == "research"
    assert r["verdict"] == "UNVALIDATED"


def test_cash_beats_gold_in_a_sustained_downtrend():
    dates = pd.bdate_range("2022-01-01", periods=200)
    up = 100 * np.cumprod(1 + np.full(80, 0.002))
    down = up[-1] * np.cumprod(1 + np.full(120, -0.004))
    s = pd.Series(np.concatenate([up, down]), index=dates)
    r = simulate(s, lookback=20, cost_rt=0.0)
    assert r["cagr_vs_gold"] > 0
    assert r["max_drawdown"] <= 0


def test_costs_reduce_terminal_wealth(trending_gold):
    free = simulate(trending_gold, lookback=20, cost_rt=0.0)
    paid = simulate(trending_gold, lookback=20, cost_rt=0.0125)
    assert paid["switches"] > 0
    assert paid["terminal_gold_wealth"] < free["terminal_gold_wealth"]


def test_start_keeps_earlier_signal_history(trending_gold):
    full = simulate(trending_gold, lookback=20, cost_rt=0.0125)
    late = simulate(trending_gold, lookback=20, cost_rt=0.0125,
                    start="2022-01-01")
    assert late["start"] == "2022-01-03"
    assert late["sessions"] < full["sessions"]
    assert 0 <= late["switches"] <= full["switches"]


def test_invalid_inputs_raise(trending_gold):
    with pytest.raises(ValueError):
        simulate(trending_gold, lookback=0)
    with pytest.raises(ValueError):
        simulate(trending_gold, cost_rt=-0.1)
    with pytest.raises(ValueError):
        simulate(pd.Series(dtype=float))
