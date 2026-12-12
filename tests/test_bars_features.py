"""Tests for live/bars.py and live/features_ta.py.

Every test builds its own bars. The real store is only read in the two
integration tests at the bottom, which are marked `realdata` and skip when the
data is absent — a unit test that depends on 34 parquet files is a test that
fails for the wrong reason on a clean checkout.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from live import bars as B
from live import features_ta as FT

ROOT = Path(__file__).resolve().parent.parent
REAL = ROOT / "final_5min" / "فولاد.parquet"


def make(days_sessions: dict[str, list[tuple[str, float, float]]],
         symbol: str = "TEST") -> pd.DataFrame:
    """Build bars from {date: [(time, price, volume), ...]}.

    A *traded* bar (volume > 0) gets a two-rial range so it is not flat; a
    *zero-volume* bar is a single carried price and therefore flat. That is the
    real relationship in a thin book, and it lets a test tell the two apart.
    """
    rows = []
    for day, entries in days_sessions.items():
        for t, px, vol in entries:
            rows.append({"DateTime": pd.Timestamp(f"{day} {t}"),
                         "Open": px, "High": px + (2 if vol else 0),
                         "Low": px, "Close": px + (1 if vol else 0),
                         "Volume": vol, "TradeCount": 1 if vol else 0,
                         "Symbol": symbol})
    df = pd.DataFrame(rows)
    return df.sort_values("DateTime").reset_index(drop=True)


def session(day: str, *, open_t: str = "09:00", n: int = 8,
            price: float = 1000.0, step: float = 1.0, vol: float = 100.0,
            flat: bool = False) -> list[tuple[str, float, float]]:
    """A regular session: n five-minute bars from open_t."""
    base = pd.Timestamp(f"{day} {open_t}")
    out = []
    for i in range(n):
        t = (base + pd.Timedelta(minutes=5 * i)).strftime("%H:%M")
        out.append((t, price + (0 if flat else i * step), 0.0 if flat else vol))
    return out


# --------------------------------------------------------------------------
# 1. the 06:10 reference bar is not a trade
# --------------------------------------------------------------------------
def test_reference_bar_is_excluded_from_the_session():
    """Every session carries one 06:10 bar stamped with the previous close.

    Keeping it would make the daily open equal yesterday's close, fabricating a
    doji every single day and silently breaking the gap_open feature.
    """
    df = make({
        "2026-12-07": [("06:10", 1000.0, 0)] + session("2026-12-07", price=1010),
        "2026-12-08": [("06:10", 1007.0, 0)] + session("2026-12-08", price=1020),
    })
    daily = B.resample(df, "1d")
    assert len(daily) == 2
    # open must come from the first *traded* bar, not the reference stamp
    assert daily["Open"].iloc[0] == pytest.approx(1010.0)
    assert daily["Open"].iloc[1] == pytest.approx(1020.0)
    assert (daily["open_source"] == "trade").all()


def test_bounds_counts_the_reference_bar():
    df = make({"2026-12-07": [("06:10", 1000.0, 0)] + session("2026-12-07")})
    b = B.session_bounds(df, open_time="09:00", close_time="12:30")
    assert b["reference_bars"] == 1
    assert b["sessions"] == 1


# --------------------------------------------------------------------------
# 2. bars outside the session
# --------------------------------------------------------------------------
def test_outside_session_bars_are_counted_and_dropped():
    df = make({
        "2026-12-07": session("2026-12-07")
        + [("18:05", 1200.0, 50), ("21:35", 1210.0, 10)],
    })
    b = B.session_bounds(df, open_time="09:00", close_time="12:30")
    assert b["outside_session_bars"] == 2
    daily = B.resample(df, "1d", open_time="09:00", close_time="12:30")
    # the stray 21:35 print must not become the day's close (session() makes the
    # last of 8 bars 09:35 at price+7, and Close is price+8-1 for traded bars)
    assert daily["Close"].iloc[0] == pytest.approx(1008.0)


def test_untraded_day_is_dropped_not_carried_forward():
    """A day with only a reference stamp is not a flat close.

    فولاد has 173 such days (13 %). Keeping them would feed a carried-forward
    price into every return.
    """
    # the untraded day carries an in-session stamp too, not only a 06:10 one:
    # that is precisely the case that used to survive as a "flat" session
    df = make({
        "2026-12-07": session("2026-12-07"),
        "2026-12-08": [("06:10", 1007.0, 0), ("09:00", 1007.0, 0),
                       ("12:20", 1007.0, 0)],
        "2026-12-09": session("2026-12-09", price=1030),
    })
    daily = B.resample(df, "1d")
    assert len(daily) == 2
    assert daily.attrs["dropped_untraded"] == 1
    assert pd.Timestamp("2026-12-08") not in daily.index


# --------------------------------------------------------------------------
# 3. per-month traded window
# --------------------------------------------------------------------------
def test_window_follows_a_schedule_change():
    """عیار traded 09:00-15:55 in 2021 and 12:00-15:00 from 2023.

    A single fixed window either deletes the morning era or the afternoon era.
    This test reproduces that shape synthetically and asserts both eras survive.
    """
    morning = []
    for d in ("2026-01-05", "2026-01-06", "2026-01-07"):
        morning += session(d, open_t="09:00", n=10)
    afternoon = []
    for d in ("2026-03-02", "2026-03-03", "2026-03-04"):
        afternoon += session(d, open_t="12:00", n=10)
    df = make({"2026-01-05": morning[:10], "2026-01-06": morning[10:20],
               "2026-01-07": morning[20:],
               "2026-03-02": afternoon[:10], "2026-03-03": afternoon[10:20],
               "2026-03-04": afternoon[20:]})

    w = B.session_windows(df)
    jan = w.loc[pd.Period("2026-01", "M")]
    mar = w.loc[pd.Period("2026-03", "M")]
    assert jan["open"] == "09:00"
    assert mar["open"] == "12:00"

    kept = B.clean(df)
    assert len(kept) == 60, "no era may be clipped by the other era's window"


def test_thin_month_inherits_the_previous_window():
    df = make({"2026-01-05": session("2026-01-05", n=10),
               "2026-01-06": session("2026-01-06", n=10),
               "2026-02-03": session("2026-02-03", n=2, open_t="11:00")})
    w = B.session_windows(df, min_bars=5)
    feb = w.loc[pd.Period("2026-02", "M")]
    assert feb["open"] == "09:00", "2 bars is noise; use January's window"


def test_stray_late_bar_does_not_stretch_the_window():
    """One bad print on a thin month must not define the session for all of it.

    20 normal sessions plus a single 21:35 print: the p98 close must stay at the
    real session end, otherwise every evening bar of that month looks legitimate.
    """
    days = {d.strftime("%Y-%m-%d"): session(d.strftime("%Y-%m-%d"), n=8)
            for d in pd.bdate_range("2026-12-01", periods=20)}
    first = next(iter(days))
    days[first] = days[first] + [("21:35", 9999.0, 1)]
    df = make(days)
    open_t, close_t, source = B.window_for(df)
    assert source == "derived"
    assert close_t < "18:00", f"one stray print moved the close to {close_t}"


# --------------------------------------------------------------------------
# 4. aggregation correctness
# --------------------------------------------------------------------------
def test_ohlcv_aggregation_is_exact():
    df = pd.DataFrame({
        "DateTime": pd.to_datetime(["2026-12-07 09:00", "2026-12-07 09:05",
                                    "2026-12-07 09:10"]),
        "Open": [10.0, 12.0, 11.0], "High": [13.0, 14.0, 12.0],
        "Low": [9.0, 11.0, 10.0], "Close": [12.0, 11.0, 11.5],
        "Volume": [100.0, 200.0, 300.0], "TradeCount": [1, 2, 3],
        "Symbol": "T",
    })
    daily = B.resample(df, "1d")
    r = daily.iloc[0]
    assert (r["Open"], r["High"], r["Low"], r["Close"]) == (10.0, 14.0, 9.0, 11.5)
    assert r["Volume"] == 600.0
    assert r["TradeCount"] == 6
    assert r["n_bars"] == 3


def test_flat_share_measures_illiquidity():
    df = make({"2026-12-07": session("2026-12-07", n=4)
               + [("09:20", 5000.0, 0), ("09:25", 5000.0, 0)]})
    # session() varies the price per bar, so only the two zero-volume bars are flat
    daily = B.resample(df, "1d")
    assert daily["flat_share"].iloc[0] == pytest.approx(2 / 6, abs=1e-4)
    assert daily["n_traded_bars"].iloc[0] == 4
    assert daily["n_bars"].iloc[0] == 6, "untraded in-session bars are still bars"


def test_open_source_says_reference_when_first_bar_never_traded():
    df = make({"2026-12-07": [("09:00", 1000.0, 0), ("09:05", 1000.0, 0)]
               + session("2026-12-07", open_t="09:10", n=3)})
    daily = B.resample(df, "1d")
    assert daily["open_source"].iloc[0] == "reference"


# --------------------------------------------------------------------------
# 5. weekly anchoring (the Persian week)
# --------------------------------------------------------------------------
def test_week_starts_on_saturday_not_sunday():
    """Tehran trades Sat..Wed. pandas' `W-SAT` ends weeks on Saturday, so a
    Sat-Wed week gets split in two. `W-FRI` is the correct anchor."""
    days = ["2026-12-05", "2026-12-06", "2026-12-07", "2026-12-09"]  # Sat..Wed
    df = make({d: session(d, n=4) for d in days})
    weekly = B.resample(df, "1w")
    assert len(weekly) == 1, "Sat..Wed must be one bucket"
    assert weekly.index[0] == pd.Timestamp("2026-12-05")


def test_week_anchor_constant_is_w_fri():
    assert B.WEEK_ANCHOR == "W-FRI"


# --------------------------------------------------------------------------
# 6. timeframe consistency
# --------------------------------------------------------------------------
@pytest.mark.parametrize("tf", ["15m", "1h", "1d", "1w"])
def test_resample_has_stable_columns(tf):
    df = make({"2026-12-07": session("2026-12-07", n=20)})
    out = B.resample(df, tf)
    for col in ("Open", "High", "Low", "Close", "Volume", "TradeCount",
                "n_bars", "n_traded_bars", "flat_share", "open_source"):
        assert col in out.columns


def test_unknown_timeframe_is_rejected():
    with pytest.raises(ValueError, match="timeframe must be"):
        B.resample(make({"2026-12-07": session("2026-12-07")}), "3d")


def test_to_records_is_json_safe():
    df = make({"2026-12-07": session("2026-12-07")})
    rows = B.to_records(B.resample(df, "1d"))
    assert set(rows[0]) >= {"date", "open", "high", "low", "close", "flat_share"}
    assert all(v is None or not isinstance(v, float) or np.isfinite(v)
               for r in rows for v in r.values())


# --------------------------------------------------------------------------
# 7. RSI edge cases the naive implementation gets wrong
# --------------------------------------------------------------------------
def test_rsi_is_100_on_a_monotonic_rise_not_nan():
    s = pd.Series(np.arange(1, 60, dtype=float))
    assert FT.rsi(s, 14).iloc[-1] == pytest.approx(100.0)


def test_rsi_is_zero_on_a_monotonic_fall():
    s = pd.Series(np.arange(60, 1, -1, dtype=float))
    assert FT.rsi(s, 14).iloc[-1] == pytest.approx(0.0)


def test_rsi_is_neutral_when_price_never_moves():
    s = pd.Series([100.0] * 40)
    assert FT.rsi(s, 14).iloc[-1] == pytest.approx(50.0)


def test_rsi_keeps_nan_during_warmup():
    s = pd.Series(np.arange(1, 40, dtype=float))
    out = FT.rsi(s, 14)
    assert out.iloc[:14].isna().all(), "warm-up must stay unknown, not zero"


# --------------------------------------------------------------------------
# 8. stochastics on a locked session
# --------------------------------------------------------------------------
def test_stochastic_returns_50_on_a_locked_range():
    """High == low means no information. 0 or NaN would both be lies."""
    frame = pd.DataFrame({
        "High": [100.0] * 20, "Low": [100.0] * 20, "Close": [100.0] * 20,
        "Open": [100.0] * 20, "Volume": [0.0] * 20, "TradeCount": [0] * 20,
        "n_bars": [1] * 20, "n_traded_bars": [0] * 20, "flat_share": [1.0] * 20,
    })
    k = FT.stoch(frame, 14)
    assert k.iloc[-1] == pytest.approx(50.0)


# --------------------------------------------------------------------------
# 9. feature frame
# --------------------------------------------------------------------------
def _long_frame(n: int = 80) -> pd.DataFrame:
    dates = pd.bdate_range("2026-01-05", periods=n)
    price = 1000 + np.cumsum(np.random.default_rng(7).normal(0, 5, n))
    frame = pd.DataFrame({
        "Open": price, "High": price + 8, "Low": price - 8,
        "Close": price, "Volume": 1e6, "TradeCount": 100,
        "n_bars": 42, "n_traded_bars": 40, "flat_share": 0.1,
        "open_source": "trade",
    }, index=pd.DatetimeIndex(dates, name="bucket"))
    return frame


def test_compute_adds_every_documented_feature():
    f = FT.compute(_long_frame())
    for col in FT.FEATURE_COLUMNS:
        assert col in f.columns, col


def test_compute_does_not_fill_warmup_with_zero():
    f = FT.compute(_long_frame(30))
    assert f["rsi14"].iloc[0:14].isna().all()


def test_coverage_exposes_a_half_empty_column():
    f = FT.compute(_long_frame(30))            # 30 rows: sma50 never completes
    cov = FT.coverage(f)
    assert cov["sma50"] == 0.0
    assert cov["ret"] > 0.9


def test_latest_reports_bars_in_bucket():
    f = FT.compute(_long_frame())
    out = FT.latest(f)
    assert out["ok"] is True
    assert out["bars_in_bucket"] == 42
    assert out["traded_bars_in_bucket"] == 40


def test_drawdown_is_negative_or_zero():
    f = FT.compute(_long_frame())
    assert (f["drawdown"] <= 1e-12).all()


def test_summary_is_json_safe():
    import json
    s = FT.summary(FT.compute(_long_frame()))
    json.dumps(s)
    assert s["trend_strength"] in ("strong", "weak", "none", "unknown")
    assert s["rsi_position"] in ("overbought", "oversold", "middle", "unknown")


def test_limit_touch_flags_a_band_sized_move():
    frame = _long_frame(40)
    frame.loc[frame.index[20], "Close"] = frame["Close"].iloc[19] * 1.06
    f = FT.compute(frame)
    assert bool(f["limit_touch"].iloc[20]) is True


# --------------------------------------------------------------------------
# 10. real store — integration, skipped when the data is absent
# --------------------------------------------------------------------------
@pytest.mark.skipif(not REAL.exists(), reason="real bar store not present")
def test_open_equals_prev_close_declines_over_the_years():
    """The most consequential data defect found in this gate.

    فولاد opens exactly at the previous close on 24 % of sessions overall — but
    the share is not flat over time, it collapses:

        2021 71 %   2022 36 %   2023 16 %   2024 8 %   2025 5 %   2026 2 %

    In the early years the opening trade is not in the feed at all; the reference
    price stands in for it. `gap_open` (an existing model feature) therefore
    measures nothing before 2023 and is meaningful after it. A feature that looks
    present for the whole history but only carries information for the last third
    is exactly the failure mode this project has been burned by.

    Asserted as a monotone decline, not as fixed percentages: the point is the
    regime change, and a test on exact numbers would break on every data refresh
    while teaching nothing.
    """
    daily = B.resample(B.load("فولاد"), "1d")
    assert len(daily) > 1000
    eq = (daily["Open"] - daily["Close"].shift(1)).abs().lt(1e-9)
    by_year = eq.groupby(daily.index.year).mean().dropna()
    assert by_year.iloc[:4].is_monotonic_decreasing, by_year.round(3).to_dict()
    assert by_year.iloc[0] > 0.5, "2021 should be dominated by reference opens"
    assert by_year.iloc[-2] < 0.10, "recent years should be real opening trades"


@pytest.mark.skipif(not REAL.exists(), reason="real bar store not present")
def test_real_symbol_has_no_untraded_sessions_left():
    daily = B.resample(B.load("فولاد"), "1d")
    assert (daily["n_traded_bars"] > 0).all()
