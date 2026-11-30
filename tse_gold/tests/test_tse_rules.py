"""Tests for tse_rules (BLUEPRINT §10, task P0.2)."""

from __future__ import annotations

import datetime as dt
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from tsegold import tse_rules
from tsegold.config import load_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "configs" / "default.yaml")


# --- fee algebra -----------------------------------------------------------

def test_stock_round_trip(cfg):
    rt = tse_rules.fee("buy", "stock", 1.0, cfg) + tse_rules.fee("sell", "stock", 1.0, cfg)
    assert rt == pytest.approx(0.012512, abs=1e-12)


def test_rotation_hurdle_matches_blueprint(cfg):
    assert tse_rules.rotation_hurdle(cfg) == pytest.approx(0.0148595 + 2 * 5e-4, abs=1e-9)


def test_fee_cost_mult_doubles_fee_only(cfg):
    base = tse_rules.fee("sell", "stock", 1e9, cfg)
    doubled = tse_rules.fee("sell", "stock", 1e9, cfg, cost_mult=2.0)
    assert doubled == pytest.approx(2 * base)


# --- band rounding ---------------------------------------------------------

def _exact_band(ref: int, pct: Fraction, tick: int) -> tuple[int, int]:
    """Reference: exact rational arithmetic, round inward to the tick."""
    hi_raw = Fraction(ref) * (1 + pct)
    lo_raw = Fraction(ref) * (1 - pct)
    hi = (hi_raw // tick) * tick
    lo = -((-lo_raw) // tick) * tick
    return int(lo), int(hi)


@pytest.mark.parametrize("pct", [Fraction(3, 100), Fraction(1, 100)])
@pytest.mark.parametrize("tick", [1, 10, 50, 100])
def test_band_limits_match_exact_arithmetic(pct, tick):
    for ref in range(1000, 200_000, 997):
        ref = (ref // tick) * tick or tick
        lo, hi = tse_rules.band_limits(float(ref), float(pct), float(tick))
        elo, ehi = _exact_band(ref, pct, tick)
        assert (lo, hi) == (elo, ehi), (ref, tick, pct)


def test_band_limits_inside_band_and_on_tick():
    lo, hi = tse_rules.band_limits(100_000.0, 0.03, 10.0)
    assert lo == 97_000.0 and hi == 103_000.0
    assert lo % 10 == 0 and hi % 10 == 0


# --- tick inference --------------------------------------------------------

def test_infer_tick_gcd():
    assert tse_rules.infer_tick([1000, 1010, 1050, 1200]) == 10.0


def test_infer_tick_rejects_non_integer():
    with pytest.raises(ValueError):
        tse_rules.infer_tick([1000.5, 1001.0])


def test_infer_tick_needs_two_prices():
    with pytest.raises(ValueError):
        tse_rules.infer_tick([1000, 1000])


# --- band overrides --------------------------------------------------------

OVERRIDES = [
    {"start_date": dt.date(1900, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03},
    {
        "start_date": dt.date(2026, 1, 1),
        "end_date": dt.date(2026, 2, 1),
        "symbol": "*",
        "band_pct": 0.01,
    },
    {"start_date": dt.date(2026, 1, 10), "end_date": None, "symbol": "خودرو", "band_pct": 0.02},
]


def test_band_default_and_wildcard():
    assert tse_rules.band_pct_for(dt.date(2025, 5, 1), "خودرو", OVERRIDES, 0.05) == 0.03


def test_band_wildcard_range():
    assert tse_rules.band_pct_for(dt.date(2026, 1, 5), "شستا", OVERRIDES, 0.05) == 0.01


def test_band_later_row_wins_and_open_ended():
    assert tse_rules.band_pct_for(dt.date(2026, 1, 15), "خودرو", OVERRIDES, 0.05) == 0.02
    # The خودرو row is open-ended, so it still applies after its start date.
    assert tse_rules.band_pct_for(dt.date(2026, 3, 1), "خودرو", OVERRIDES, 0.05) == 0.02
    # Other symbols fall back to the wildcard row after the window closes.
    assert tse_rules.band_pct_for(dt.date(2026, 3, 1), "شستا", OVERRIDES, 0.05) == 0.03


def test_band_empty_overrides_uses_default():
    assert tse_rules.band_pct_for(dt.date(2026, 1, 5), "x", [], 0.03) == 0.03


# --- lock detection --------------------------------------------------------

def test_lock_flags_pinned_bars():
    lo, hi = 97.0, 103.0
    low = np.array([103.0, 101.0, 97.0, 99.0])
    high = np.array([103.0, 103.0, 97.0, 101.0])
    up, down = tse_rules.lock_flags(low, high, lo, hi, tol=0.0)
    assert up.tolist() == [True, False, False, False]
    assert down.tolist() == [False, False, True, False]


def test_lock_flags_touch_is_not_pinned():
    # Touches the upper limit at its high but the bar range is not pinned.
    up, _ = tse_rules.lock_flags(np.array([100.0]), np.array([103.0]), 97.0, 103.0, tol=0.0)
    assert not up[0]


def test_lock_flags_tolerance():
    up, _ = tse_rules.lock_flags(np.array([102.0]), np.array([103.0]), 97.0, 103.0, tol=1.0)
    assert up[0]


# --- fill model ------------------------------------------------------------

def _bars(n=6, value=1e9, high=101.0, low=99.0, close=100.0):
    return {
        "high": np.full(n, high),
        "low": np.full(n, low),
        "close": np.full(n, close),
        "value": np.full(n, value),
    }


LO, HI, TICK = 97.0, 103.0, 1.0


def test_fill_no_fill_on_pinned_side(cfg):
    bars = _bars(low=103.0, high=103.0, close=103.0)  # locked up
    slices, unfilled = tse_rules.fill_order("buy", 1e8, bars, LO, HI, cfg, tick=TICK)
    assert slices == [] and unfilled == pytest.approx(1e8)


def test_fill_buy_not_blocked_at_lower_limit(cfg):
    bars = _bars(low=97.0, high=97.0, close=97.0)  # locked down: buys fill
    slices, _ = tse_rules.fill_order("buy", 1e8, bars, LO, HI, cfg, tick=TICK)
    assert len(slices) > 0


def test_fill_sell_pinned_at_lower_limit(cfg):
    bars = _bars(low=97.0, high=97.0, close=97.0)
    slices, unfilled = tse_rules.fill_order("sell", 1e8, bars, LO, HI, cfg, tick=TICK)
    assert slices == [] and unfilled == pytest.approx(1e8)


def test_fill_participation_cap_respected(cfg):
    bars = _bars(value=1e9)
    slices, _ = tse_rules.fill_order("buy", 1e9, bars, LO, HI, cfg, tick=TICK)
    cap = cfg.tse.participation_cap * cfg.backtest.pessimism.fill_mult * 1e9
    assert all(s["take"] <= cap + 1e-6 for s in slices)


def test_fill_slippage_rises_with_participation(cfg):
    bars = _bars(n=1, value=1e10)
    small, _ = tse_rules.fill_order("buy", 1e6, bars, LO, HI, cfg, tick=TICK)
    big, _ = tse_rules.fill_order("buy", 4e8, bars, LO, HI, cfg, tick=TICK)
    assert big[0]["slip"] > small[0]["slip"]


def test_fill_mult_half_halves_filled_value(cfg):
    bars = _bars(n=1, value=1e12)  # ample volume: fill is capped by participation
    _, unf_full = tse_rules.fill_order("buy", 1e12, bars, LO, HI, cfg, tick=TICK)
    half_cfg = cfg.model_copy(deep=True)
    half_cfg.backtest.pessimism.fill_mult = 0.5
    s_half, unf_half = tse_rules.fill_order("buy", 1e12, bars, LO, HI, half_cfg, tick=TICK)
    filled_full = 1e12 - unf_full
    filled_half = 1e12 - unf_half
    assert filled_half == pytest.approx(0.5 * filled_full)
    assert sum(s["take"] for s in s_half) == pytest.approx(filled_half)


def test_fill_latency_skips_bars(cfg):
    bars = _bars(n=5, value=1e9)
    lat = cfg.model_copy(deep=True)
    lat.backtest.pessimism.latency_bars = 2
    slices, _ = tse_rules.fill_order("buy", 1e9, bars, LO, HI, lat, tick=TICK)
    assert min(s["bar_index"] for s in slices) == 2


def test_fill_prices_clipped_to_band(cfg):
    bars = _bars(n=1, value=1e9, high=103.0, low=103.0, close=103.0)
    bars["low"] = np.array([101.0])  # not pinned
    slices, _ = tse_rules.fill_order("buy", 1e6, bars, LO, HI, cfg, tick=TICK)
    assert slices[0]["price"] <= HI


def test_fill_unfilled_is_exact(cfg):
    bars = _bars(n=2, value=1e7)
    cap = cfg.tse.participation_cap * 1e7
    slices, unfilled = tse_rules.fill_order("sell", 5e7, bars, LO, HI, cfg, tick=TICK)
    total_take = sum(s["take"] for s in slices)
    assert total_take + unfilled == pytest.approx(5e7)
    assert total_take == pytest.approx(min(5e7, 2 * cap))


def test_fill_zero_order_is_noop(cfg):
    slices, unfilled = tse_rules.fill_order("buy", 0.0, _bars(), LO, HI, cfg, tick=TICK)
    assert slices == [] and unfilled == 0.0
