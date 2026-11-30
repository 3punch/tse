"""Synthetic-data tests for data_preprocessing (P0.4). Real files are never touched here.

Covers: sessions builder in Asia/Tehran, A1 extreme-gap flag and label exclusion,
no forward fill across halts, reconstructed limits and band fallback, locks,
and contract casts (Float32 prices, Categorical symbol).
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from tsegold import data_preprocessing as dp
from tsegold.config import load_config

ROOT = Path(__file__).resolve().parents[1]
CFG = load_config(ROOT / "configs" / "default.yaml")
D = dt.date


def _raw(rows: list[tuple[str, dt.datetime, float, float, float, float, float]]) -> pl.DataFrame:
    """rows: (symbol, bar_start_local, open, high, low, close, volume)."""
    return pl.DataFrame(
        {
            "symbol": [r[0] for r in rows],
            "dt_local": [r[1] for r in rows],
            "open": [r[2] for r in rows],
            "high": [r[3] for r in rows],
            "low": [r[4] for r in rows],
            "close": [r[5] for r in rows],
            "volume": [r[6] for r in rows],
            "trade_count": [1] * len(rows),
        },
        schema_overrides={"dt_local": pl.Datetime("us")},
    )


def _day_bars(
    sym: str, day: D, px: float, n: int = 3, vol: float = 100.0, o: float | None = None
) -> list:
    """n traded 5-min bars from 09:00 local at price px (flat bars unless o given)."""
    out = []
    start = dt.datetime.combine(day, dt.time(9, 0))
    for i in range(n):
        t = start + dt.timedelta(minutes=5 * i)
        op = px if (i > 0 or o is None) else o
        out.append((sym, t, op, px, px, px, vol))
    return out


def _build(raw: pl.DataFrame, overrides=None, fallback=0.05):
    overrides = (
        overrides
        if overrides is not None
        else [{"start_date": D(1900, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03}]
    )
    ticks = {s: 1.0 for s in raw["symbol"].unique().to_list()}
    bars, _quar, counts = dp.prepare_bars(raw, CFG)
    n_sym = raw["symbol"].n_unique()
    sess = dp.build_sessions_table(bars, n_sym, CFG, overrides, fallback)
    bars_out, sd, c2 = dp.build_symbol_days(bars, sess, ticks, overrides, CFG, fallback)
    return bars_out, sd, sess, {**counts, **c2}


# ---------------------------------------------------------------- sessions and timezone


def test_sessions_utc_is_tehran_local_minus_3h30() -> None:
    # Sat 2026-10-17 (weekday 5 in Python terms). Tehran is UTC+3:30 with no DST.
    raw = _raw(
        _day_bars("A", D(2026, 10, 17), 1000.0)
        + _day_bars("B", D(2026, 10, 17), 500.0)
        + _day_bars("C", D(2026, 10, 17), 300.0)
    )
    bars, _, _ = dp.prepare_bars(raw, CFG)
    sess = dp.build_sessions_table(
        bars,
        3,
        CFG,
        [{"start_date": D(1900, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03}],
        0.05,
    )
    row = sess.row(0, named=True)
    assert row["is_trading_day"] is True
    assert row["open_ts_utc"] == dt.datetime(2026, 10, 17, 5, 30, tzinfo=dt.UTC)  # 09:00 Tehran
    assert row["preopen_ts_utc"] == dt.datetime(2026, 10, 17, 5, 15, tzinfo=dt.UTC)  # 08:45 Tehran


def test_bar_end_is_start_plus_five_minutes_utc() -> None:
    raw = _raw(_day_bars("A", D(2026, 10, 18), 1000.0, n=1))
    bars, _, _ = dp.prepare_bars(raw, CFG)
    assert bars["ts_utc"][0] == dt.datetime(2026, 10, 18, 5, 35, tzinfo=dt.UTC)


def test_missing_weekday_reported_not_dropped() -> None:
    # Sat and Mon traded, Sun has no bars -> Sun listed as missing_or_closed.
    raw = _raw(_day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("A", D(2026, 10, 19), 1000.0))
    bars, _, _ = dp.prepare_bars(raw, CFG)
    sess = dp.build_sessions_table(
        bars,
        1,
        CFG,
        [{"start_date": D(1900, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03}],
        0.05,
    )
    sun = sess.filter(pl.col("session_date") == D(2026, 10, 18))
    assert sun.height == 1
    assert sun["status"][0] == "missing_or_closed"
    assert sun["is_trading_day"][0] is False


# ---------------------------------------------------------------- limits and A1


def test_reconstructed_limits_match_band_formula() -> None:
    # Day 1 closes at 1000. Day 2 (wildcard band 3%) limits: 970 and 1030 at tick 1.
    raw = _raw(_day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("A", D(2026, 10, 18), 1010.0))
    _, sd, _, _ = _build(raw)
    day2 = sd.filter(pl.col("session_date") == D(2026, 10, 18)).row(0, named=True)
    assert day2["ref_price"] == pytest.approx(1000.0)
    assert day2["limit_price_min"] == pytest.approx(970.0)
    assert day2["limit_price_max"] == pytest.approx(1030.0)
    assert day2["limit_is_reconstructed"] is True
    assert day2["band_matched"] is True


def test_band_fallback_default_when_no_row_matches() -> None:
    raw = _raw(_day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("A", D(2026, 10, 18), 1000.0))
    overrides = [{"start_date": D(2030, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03}]
    _, sd, _, counts = _build(raw, overrides=overrides, fallback=0.05)
    day2 = sd.filter(pl.col("session_date") == D(2026, 10, 18)).row(0, named=True)
    assert day2["band_pct_used"] == pytest.approx(0.05)
    assert day2["band_matched"] is False
    assert day2["limit_price_max"] == pytest.approx(1050.0)
    assert counts["band_default_used_rows"] >= 1


def test_first_session_has_no_reference_and_no_limits() -> None:
    raw = _raw(_day_bars("A", D(2026, 10, 17), 1000.0))
    _, sd, _, _ = _build(raw)
    row = sd.row(0, named=True)
    assert row["ref_price"] is None
    assert row["limit_is_reconstructed"] is False
    assert row["locked_up_window"] is False


def test_a1_extreme_gap_flagged_and_next_session_excluded() -> None:
    # Day1 close 1000. Day2 opens at 500 (ratio 0.5) -> extreme. Day3 normal.
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d2 = _day_bars("A", D(2026, 10, 18), 500.0, o=500.0)
    d3 = _day_bars("A", D(2026, 10, 19), 520.0)
    _, sd, _, counts = _build(_raw(d1 + d2 + d3))
    flags = {r["session_date"]: r for r in sd.iter_rows(named=True)}
    assert flags[D(2026, 10, 18)]["is_extreme_gap"] is True
    assert flags[D(2026, 10, 18)]["label_excluded"] is True
    assert flags[D(2026, 10, 19)]["is_extreme_gap"] is False
    assert flags[D(2026, 10, 19)]["label_excluded"] is True  # next session excluded
    assert counts["extreme_gap_sessions"] == 1


def test_a1_upper_gap_flagged() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d2 = _day_bars("A", D(2026, 10, 18), 1700.0, o=1700.0)
    _, sd, _, _ = _build(_raw(d1 + d2))
    row = sd.filter(pl.col("session_date") == D(2026, 10, 18)).row(0, named=True)
    assert row["is_extreme_gap"] is True


def test_a1_exclusion_does_not_forward_fill_and_is_per_symbol() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("B", D(2026, 10, 17), 200.0)
    d2 = _day_bars("A", D(2026, 10, 18), 400.0, o=400.0) + _day_bars("B", D(2026, 10, 18), 201.0)
    _, sd, _, _ = _build(_raw(d1 + d2))
    b = sd.filter((pl.col("symbol") == "B") & (pl.col("session_date") == D(2026, 10, 18))).row(
        0, named=True
    )
    assert b["is_extreme_gap"] is False
    assert b["label_excluded"] is False


def test_halt_is_not_forward_filled() -> None:
    # A trades Sat, halted Sun (no bars, but Sun is a trading weekday), trades Mon.
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d3 = _day_bars("A", D(2026, 10, 19), 1000.0)
    raw = _raw(d1 + d3 + _day_bars("B", D(2026, 10, 18), 300.0))
    _, sd, _, _ = _build(raw)
    halt = sd.filter((pl.col("symbol") == "A") & (pl.col("session_date") == D(2026, 10, 18))).row(
        0, named=True
    )
    assert halt["n_bars"] == 0
    assert halt["halted"] is True
    assert halt["tradable"] is False
    assert halt["open_raw"] is None
    assert halt["close_last_raw"] is None
    mon = sd.filter((pl.col("symbol") == "A") & (pl.col("session_date") == D(2026, 10, 19))).row(
        0, named=True
    )
    # Reference for Monday is the last traded close on Saturday, not a filled Sunday value.
    assert mon["ref_price"] is None  # previous trading row (Sun) did not trade


def test_corporate_action_suspect_fires_on_reopening_gap_across_halt() -> None:
    # A trades Sat at 1000, halted Sun (no bars), reopens Mon at 400 (ratio 0.4).
    # Strict ref_price is null (Sun did not trade) so is_extreme_gap is False,
    # but the forward-filled reference (1000) makes it a corporate-action suspect.
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d3 = _day_bars("A", D(2026, 10, 19), 400.0, o=400.0)
    raw = _raw(d1 + d3 + _day_bars("B", D(2026, 10, 18), 300.0))
    _, sd, _, counts = _build(raw)
    mon = sd.filter((pl.col("symbol") == "A") & (pl.col("session_date") == D(2026, 10, 19))).row(
        0, named=True
    )
    assert mon["ref_price"] is None  # strict rule: previous session (Sun) did not trade
    assert mon["is_extreme_gap"] is False  # strict gap cannot fire without a reference
    assert mon["corporate_action_suspect"] is True  # ffill reference 1000 -> 0.4 ratio
    assert mon["label_excluded"] is True
    assert counts["corporate_action_suspect_sessions"] >= 1


def test_corporate_action_suspect_not_fired_on_normal_days_and_adj_factor_is_one() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d2 = _day_bars("A", D(2026, 10, 18), 1010.0)
    bars_out, sd, _, _ = _build(_raw(d1 + d2))
    assert sd["corporate_action_suspect"].any() is False
    assert bars_out["adj_factor"].unique().to_list() == [1.0]


# ---------------------------------------------------------------- locks


def test_lock_up_detected_when_whole_bar_at_upper_limit() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    # Day 2 ref 1000, hi 1030. Bar pinned at 1030 for all three bars.
    d2 = [
        (
            "A",
            dt.datetime(2026, 10, 18, 9, 0) + dt.timedelta(minutes=5 * i),
            1030.0,
            1030.0,
            1030.0,
            1030.0,
            100.0,
        )
        for i in range(3)
    ]
    _, sd, _, _ = _build(_raw(d1 + d2))
    row = sd.filter(pl.col("session_date") == D(2026, 10, 18)).row(0, named=True)
    assert row["lock_frac_up"] == pytest.approx(1.0)
    assert row["locked_up_window"] is True


# ---------------------------------------------------------------- casts and contracts


def test_bars_contract_casts_and_validates() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("B", D(2026, 10, 17), 200.0)
    d2 = _day_bars("A", D(2026, 10, 18), 1010.0) + _day_bars("B", D(2026, 10, 18), 201.0)
    bars_out, sd, sess, _ = _build(_raw(d1 + d2))
    out = dp.to_contract(bars_out, "bars_5m")
    assert out.schema["open"] == pl.Float32
    assert out.schema["close"] == pl.Float32
    assert out.schema["symbol"] == pl.Categorical
    assert out.schema["value_is_approx"] == pl.Boolean
    assert out["adj_factor"].unique().to_list() == [1.0]
    sd_out = dp.to_contract(sd, "symbol_days")
    assert sd_out.schema["open_raw"] == pl.Float32
    sess_out = dp.to_contract(sess, "sessions")
    assert sess_out.schema["open_ts_utc"] == pl.Datetime("us", "UTC")


def test_value_approx_flag_true_on_every_bar() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    bars_out, _, _, _ = _build(_raw(d1))
    assert bars_out["value_is_approx"].all()

# ---------------------------------------------------------------- approved flags (A10-A13)

def test_limit_missing_flag_true_exactly_when_no_reference() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0)
    d2 = _day_bars("A", D(2026, 10, 18), 1010.0)
    _, sd, _, _ = _build(_raw(d1 + d2))
    first = sd.row(0, named=True)
    second = sd.filter(pl.col("session_date") == D(2026, 10, 18)).row(0, named=True)
    assert first["limit_missing_no_ref_price"] is True
    assert second["limit_missing_no_ref_price"] is False


def test_listing_proxy_flag_true_for_every_row() -> None:
    d1 = _day_bars("A", D(2026, 10, 17), 1000.0) + _day_bars("B", D(2026, 10, 17), 200.0)
    _, sd, _, _ = _build(_raw(d1))
    assert sd["listing_date_is_proxied"].all()


def test_tick_inferred_flag_follows_universe_config() -> None:
    raw = _raw(_day_bars("A", D(2026, 10, 17), 1000.0))
    bars, _, _ = dp.prepare_bars(raw, CFG)
    ticks = {"A": 1.0}
    overrides = [{"start_date": D(1900, 1, 1), "end_date": None, "symbol": "*", "band_pct": 0.03}]
    sess = dp.build_sessions_table(bars, 1, CFG, overrides, 0.05)
    _, sd, _ = dp.build_symbol_days(bars, sess, ticks, overrides, CFG, 0.05,
                                    inferred_tick_symbols=frozenset({"A"}))
    assert sd["tick_is_inferred"].all()
