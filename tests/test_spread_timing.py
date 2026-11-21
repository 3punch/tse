"""Hermetic tests for the M11 spread timing simulator."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from live.spread_timing import simulate


@pytest.fixture(scope="module")
def spread_frame():
    dates = pd.bdate_range("2022-01-01", periods=700)
    bench = 100 * np.cumprod(1 + np.full(700, 0.0005))
    ratio = 0.70 + 0.04 * np.sin(np.arange(700) / 8.0)
    return pd.DataFrame({"timestamp": dates, "cheap": bench * ratio,
                         "bench": bench})


def test_basic_labels_and_shape(spread_frame):
    r = simulate(spread_frame, cheap="cheap", benchmark="bench")
    assert r["status"] == "research"
    assert r["verdict"] == "UNVALIDATED"
    assert r["decisions"] > 0
    assert r["evaluated_sessions"] >= r["decisions"] * 10
    assert np.isfinite(r["cagr_vs_gold"])


def test_start_and_timezone(spread_frame):
    aware = spread_frame.copy()
    aware["timestamp"] = aware["timestamp"].dt.tz_localize("UTC")
    r = simulate(aware, cheap="cheap", benchmark="bench", start="2024-01-01")
    assert r["start"] >= "2024-01-01"


def test_costs_reduce_terminal(spread_frame):
    free = simulate(spread_frame, cheap="cheap", benchmark="bench", cost_rt=0)
    paid = simulate(spread_frame, cheap="cheap", benchmark="bench", cost_rt=0.0125)
    assert paid["terminal_gold_wealth"] <= free["terminal_gold_wealth"]


def test_bad_inputs_raise(spread_frame):
    with pytest.raises(ValueError):
        simulate(spread_frame, cheap="nope", benchmark="bench")
    with pytest.raises(ValueError):
        simulate(spread_frame, cheap="cheap", benchmark="bench", threshold=0)
