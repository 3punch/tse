"""Tests for tse_rules.py (P0.2). Written first per BLUEPRINT.md §9.

Covers: band_limits, infer_tick, band_pct_for, lock_flags, fee,
rotation_hurdle, fill_order.
"""

from __future__ import annotations

import math
from datetime import date
from fractions import Fraction

import numpy as np
import pandas as pd
import pytest

from tsegold import tse_rules as R
from tsegold.config import Config

# ---------------------------------------------------------------------------
# Fixture config
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg():
    return Config.load()


# ---------------------------------------------------------------------------
# band_limits
# ---------------------------------------------------------------------------

def test_band_limits_basic():
    lo, hi = R.band_limits(1000.0, 0.03, 1.0)
    assert hi == 1030.0
    assert lo == 970.0


def test_band_limits_rounds_inward_to_tick():
    lo, hi = R.band_limits(1000.0, 0.03, 10.0)
    assert hi == 1030.0
    assert lo == 970.0


def test_band_limits_eps_guard():
    lo, hi = R.band_limits(1000.0, 0.03, 3.0)
    assert hi == 1029.0
    assert lo == 972.0


# ---------------------------------------------------------------------------
# band_limits vs exact Fraction arithmetic over a grid of prices
# ---------------------------------------------------------------------------

def _band_limits_fraction(ref_price, band_pct, tick):
    rp = Fraction(str(ref_price))
    bp = Fraction(str(band_pct))
    tk = Fraction(str(tick))
    hi_val = rp * (1 + bp) / tk
    hi = math.floor(hi_val) * tk
    lo_val = rp * (1 - bp) / tk
    lo = math.ceil(lo_val) * tk
    return float(lo), float(hi)


@pytest.mark.parametrize("ref_price", [100.0, 100.5, 999.99, 5000.0, 12345.67])
@pytest.mark.parametrize("tick", [1.0, 10.0, 50.0, 100.0])
@pytest.mark.parametrize("band_pct", [0.03, 0.01])
def test_band_limits_matches_fraction(ref_price, tick, band_pct):
    lo, hi = R.band_limits(ref_price, band_pct, tick)
    exp_lo, exp_hi = _band_limits_fraction(ref_price, band_pct, tick)
    assert abs(lo - exp_lo) < 1e-9, f"lo: {lo} != {exp_lo}"
    assert abs(hi - exp_hi) < 1e-9, f"hi: {hi} != {exp_hi}"


# ---------------------------------------------------------------------------
# infer_tick
# ---------------------------------------------------------------------------

def test_infer_tick_uniform_grid():
    prices = np.array([100.0, 110.0, 120.0, 130.0, 140.0])
    assert R.infer_tick(prices) == 10.0


def test_infer_tick_mixed_differences():
    prices = np.array([100.0, 105.0, 110.0, 115.0])
    assert R.infer_tick(prices) == 5.0


def test_infer_tick_ignores_zero_and_negative_diffs():
    prices = np.array([100.0, 100.0, 105.0, 105.0, 110.0])
    assert R.infer_tick(prices) == 5.0


def test_infer_tick_single_price():
    prices = np.array([100.0])
    assert R.infer_tick(prices) == 0.0


def test_infer_tick_all_same():
    prices = np.array([100.0, 100.0, 100.0])
    assert R.infer_tick(prices) == 0.0


# ---------------------------------------------------------------------------
# band_pct_for
# ---------------------------------------------------------------------------

def _overrides_df():
    return pd.DataFrame(
        {
            "symbol": ["*", "SYM01", "SYM01", "SYM02"],
            "start_date": [
                date(2000, 1, 1),
                date(2020, 1, 1),
                date(2023, 1, 1),
                date(2020, 1, 1),
            ],
            "end_date": [
                date(2099, 12, 31),
                date(2022, 12, 31),
                None,
                date(2022, 12, 31),
            ],
            "band_pct": [0.03, 0.02, 0.015, 0.025],
        }
    )


def test_band_pct_for_default_when_no_match():
    df = _overrides_df()
    assert R.band_pct_for(date(2024, 1, 1), "SYM99", df, 0.03) == 0.03


def test_band_pct_for_wildcard():
    df = _overrides_df()
    assert R.band_pct_for(date(2024, 1, 1), "SYM03", df, 0.03) == 0.03


def test_band_pct_for_exact_symbol():
    df = _overrides_df()
    assert R.band_pct_for(date(2021, 6, 1), "SYM01", df, 0.03) == 0.02


def test_band_pct_for_later_row_wins():
    df = _overrides_df()
    assert R.band_pct_for(date(2024, 1, 1), "SYM01", df, 0.03) == 0.015


def test_band_pct_for_open_ended_end_date():
    df = _overrides_df()
    assert R.band_pct_for(date(2025, 1, 1), "SYM01", df, 0.03) == 0.015


def test_band_pct_for_outside_range():
    df = _overrides_df()
    assert R.band_pct_for(date(2019, 1, 1), "SYM01", df, 0.03) == 0.03


# ---------------------------------------------------------------------------
# lock_flags
# ---------------------------------------------------------------------------

def test_lock_flags_up_lock():
    low = np.array([1030.0, 100.0, 1027.0])
    high = np.array([1030.0, 101.0, 1030.0])
    lo = np.array([970.0, 97.0, 970.0])
    hi = np.array([1030.0, 103.0, 1030.0])
    up, _down = R.lock_flags(low, high, lo, hi, tol=1.0)
    assert bool(up[0]) is True   # pinned at upper limit
    assert bool(up[1]) is False  # not pinned
    assert bool(up[2]) is False  # low=1027 < hi-tol=1029, not pinned


def test_lock_flags_down_lock():
    low = np.array([970.0, 100.0, 973.0])
    high = np.array([970.0, 101.0, 973.0])
    lo = np.array([970.0, 97.0, 970.0])
    hi = np.array([1030.0, 103.0, 1030.0])
    _up, down = R.lock_flags(low, high, lo, hi, tol=1.0)
    assert bool(down[0]) is True   # pinned at lower limit
    assert bool(down[1]) is False  # not pinned
    assert bool(down[2]) is False  # high=973 > lo+tol=971, not pinned


def test_lock_flags_no_lock():
    low = np.array([980.0, 990.0])
    high = np.array([1020.0, 1010.0])
    lo = np.array([970.0, 970.0])
    hi = np.array([1030.0, 1030.0])
    up, down = R.lock_flags(low, high, lo, hi, tol=1.0)
    assert not bool(up.any())
    assert not bool(down.any())


# ---------------------------------------------------------------------------
# fee
# ---------------------------------------------------------------------------

def test_fee_stock(cfg):
    f = R.fee("BUY", "stock", 1000000.0, cfg)
    assert abs(f - 0.003712 * 1000000.0) < 1e-6


def test_fee_stock_sell(cfg):
    f = R.fee("SELL", "stock", 1000000.0, cfg)
    assert abs(f - 0.0088 * 1000000.0) < 1e-6


def test_fee_fund(cfg):
    f = R.fee("BUY", "fund", 1000000.0, cfg)
    assert abs(f - 0.00116 * 1000000.0) < 1e-6


def test_fee_unknown_class_raises(cfg):
    with pytest.raises(ValueError):
        R.fee("BUY", "unknown_class", 1000000.0, cfg)


# ---------------------------------------------------------------------------
# rotation_hurdle
# ---------------------------------------------------------------------------

def test_rotation_hurdle_matches_config(cfg):
    expected = (
        cfg.tse.fees.fund.sell
        + cfg.tse.fees.stock.buy
        + cfg.tse.fees.stock.sell
        + cfg.tse.fees.fund.buy
        + 2.0 * (cfg.tse.slippage.base_bps / 1e4)
    )
    assert abs(R.rotation_hurdle(cfg) - expected) < 1e-12


def test_rotation_hurdle_default_value(cfg):
    expected = 0.0148595 + 2 * 5e-4
    assert abs(R.rotation_hurdle(cfg) - expected) < 1e-9


# ---------------------------------------------------------------------------
# Stock round trip
# ---------------------------------------------------------------------------

def test_stock_round_trip(cfg):
    buy_fee = R.fee("BUY", "stock", 1.0, cfg)
    sell_fee = R.fee("SELL", "stock", 1.0, cfg)
    assert abs((buy_fee + sell_fee) - 0.012512) < 1e-12


# ---------------------------------------------------------------------------
# Gold fund -> stock -> gold fund round trip
# ---------------------------------------------------------------------------

def test_gold_fund_stock_gold_fund_round_trip(cfg):
    total = (
        R.fee("SELL", "fund", 1.0, cfg)
        + R.fee("BUY", "stock", 1.0, cfg)
        + R.fee("SELL", "stock", 1.0, cfg)
        + R.fee("BUY", "fund", 1.0, cfg)
    )
    assert abs(total - 0.0148595) < 1e-12


# ---------------------------------------------------------------------------
# fill_order
# ---------------------------------------------------------------------------

def _make_bar(high, low, close, value):
    return {"high": high, "low": low, "close": close, "value": value}


def test_fill_order_no_fill_on_pinned_side(cfg):
    bars = [_make_bar(high=1030.0, low=1030.0, close=1030.0, value=1000000.0)]
    slices, unfilled = R.fill_order(
        "BUY", 500000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    assert len(slices) == 0
    assert abs(unfilled - 500000.0) < 1e-9


def test_fill_order_no_fill_on_pinned_side_sell(cfg):
    bars = [_make_bar(high=970.0, low=970.0, close=970.0, value=1000000.0)]
    slices, unfilled = R.fill_order(
        "SELL", 500000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    assert len(slices) == 0
    assert abs(unfilled - 500000.0) < 1e-9


def test_fill_order_participation_cap(cfg):
    bars = [_make_bar(high=1000.0, low=990.0, close=1000.0, value=1000000.0)]
    slices, _unfilled = R.fill_order(
        "BUY", 500000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    assert len(slices) == 1
    cap = cfg.tse.participation_cap * cfg.backtest.pessimism.fill_mult * bars[0]["value"]
    assert abs(slices[0]["value"] - min(500000.0, cap)) < 1e-9


def test_fill_order_slippage_rises_with_participation(cfg):
    bars = [_make_bar(high=1000.0, low=990.0, close=1000.0, value=1000000.0)]
    slices_small, _ = R.fill_order(
        "BUY", 10000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    slices_large, _ = R.fill_order(
        "BUY", 400000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    assert slices_large[0]["price"] > slices_small[0]["price"]


def test_fill_order_fill_mult_halves_filled_value(cfg):
    bars = [_make_bar(high=1000.0, low=990.0, close=1000.0, value=1000000.0)]
    slices_full, _ = R.fill_order(
        "BUY", 500000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    cfg_half = Config.load(overrides={"backtest.pessimism.fill_mult": 0.5})
    slices_half, _ = R.fill_order(
        "BUY", 500000.0, bars, lo=970.0, hi=1030.0, cfg=cfg_half
    )
    assert abs(slices_half[0]["value"] - slices_full[0]["value"] * 0.5) < 1e-9


def test_fill_order_latency_bars_skips_bars(cfg):
    bars = [
        _make_bar(high=1000.0, low=990.0, close=1000.0, value=1000000.0),
        _make_bar(high=1000.0, low=990.0, close=1000.0, value=1000000.0),
    ]
    slices_0, _ = R.fill_order(
        "BUY", 100000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    cfg_latency = Config.load(overrides={"backtest.pessimism.latency_bars": 1})
    slices_1, _ = R.fill_order(
        "BUY", 100000.0, bars, lo=970.0, hi=1030.0, cfg=cfg_latency
    )
    assert slices_0[0]["bar_index"] == 0
    assert slices_1[0]["bar_index"] == 1


def test_fill_order_prices_clipped_to_band(cfg):
    bars = [_make_bar(high=2000.0, low=100.0, close=1000.0, value=1000000.0)]
    slices, _ = R.fill_order(
        "BUY", 100000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    assert 970.0 <= slices[0]["price"] <= 1030.0


def test_fill_order_unfilled_value_reported_exactly(cfg):
    bars = [_make_bar(high=1000.0, low=990.0, close=1000.0, value=100000.0)]
    _slices, unfilled = R.fill_order(
        "BUY", 1000000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    cap = cfg.tse.participation_cap * cfg.backtest.pessimism.fill_mult * bars[0]["value"]
    assert abs(unfilled - (1000000.0 - cap)) < 1e-9


def test_fill_order_span_multiple_bars(cfg):
    bars = [
        _make_bar(high=1000.0, low=990.0, close=1000.0, value=100000.0),
        _make_bar(high=1000.0, low=990.0, close=1000.0, value=100000.0),
        _make_bar(high=1000.0, low=990.0, close=1000.0, value=100000.0),
    ]
    slices, unfilled = R.fill_order(
        "BUY", 200000.0, bars, lo=970.0, hi=1030.0, cfg=cfg
    )
    cap = cfg.tse.participation_cap * cfg.backtest.pessimism.fill_mult * 100000.0
    total_filled = sum(s["value"] for s in slices)
    assert abs(total_filled - min(200000.0, 3 * cap)) < 1e-9
    assert abs(unfilled - max(0.0, 200000.0 - 3 * cap)) < 1e-9