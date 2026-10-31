"""Tests for data_preprocessing.py (P0.4). Written first per BLUEPRINT.md section 9.

Covers: read_bars_5m adapter (explicit timezone, G13), tz conversion across
the 2022 DST change, session assignment, no bar crossing a session boundary,
band/lock flags on a pinned bar, known ex-date (adjusted return stays inside
the band), symbol_days aggregates equal manual sums, adv20_value excludes the
current day, adv20 truncation invariance, halt + shortened session rows and
the macro unit-break detector (sections 2, 6, 7.1-7.5, 8.1, 12).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pandas as pd
import pytest

from tsegold import calendar as C
from tsegold import data_preprocessing as DP
from tsegold.config import Config
from tsegold.contracts import get_contract, validate_table


@pytest.fixture
def cfg():
    # Use 'stop' policy for unit tests (the project file uses 'quarantine'
    # for the real 2025 bars run).
    return Config.load(overrides={'inputs.outside_session_traded_policy': 'stop'})


# ---------------------------------------------------------------------------
# Synthetic bar helpers
# ---------------------------------------------------------------------------


def _tehran_utc(d: date, hhmm: str):
    return datetime.combine(d, time.fromisoformat(hhmm), tzinfo=C._tehran_tz()).astimezone(UTC)


def _bars_for(sym, day, price, vol=1000.0, open_h="09:00", close_h="12:30"):
    """Flat bars for one symbol-day. ts_utc is the bar END time (section 7.1)."""
    t = _tehran_utc(day, open_h) + timedelta(minutes=5)
    t1 = _tehran_utc(day, close_h)
    rows = []
    while t <= t1:
        rows.append({
            "symbol": sym, "ts_utc": t,
            "open": float(price), "high": float(price), "low": float(price),
            "close": float(price), "volume": float(vol), "value": float(vol * price),
            "trade_count": 10, "available_at": t, "is_tal": False,
        })
        t += timedelta(minutes=5)
    return pd.DataFrame(rows)


def _all_bars(*frames):
    return pd.concat(frames, ignore_index=True)


D1, D2, D3, D4, D5 = (date(2023, 7, 15) + timedelta(days=i) for i in range(5))


# ---------------------------------------------------------------------------
# read_bars_5m adapter
# ---------------------------------------------------------------------------


def _write_raw_parquet(tmp_path, naive=True):
    ts = pd.Timestamp("2023-07-15 09:05:00")
    aware = ts if naive else ts.tz_localize("UTC")
    df = pd.DataFrame({
        "ts": [aware, aware, aware],
        "symbol": ["SYM01", "SYM01", "SYM02"],
        "category": ["x", "x", "y"],
        "Open": np.array([1000, 1000, 2000], dtype="int64"),
        "High": np.array([1001, 1001, 2001], dtype="int64"),
        "Low": np.array([999, 999, 1999], dtype="int64"),
        "Close": np.array([1000, 1000, 2000], dtype="int64"),
        "Volume": np.array([500, 500, 700], dtype="int64"),
        "TradeCount": np.array([7, 7, 9], dtype="int64"),
    })
    path = tmp_path / "bars.parquet"
    df.to_parquet(path, index=False)
    return path


def test_read_bars_5m_naive_ts_without_tz_raises(tmp_path, cfg):
    """G13: a naive timestamp is ambiguous; never guess the timezone."""
    path = _write_raw_parquet(tmp_path, naive=True)
    with pytest.raises(ValueError, match="tz"):
        DP.read_bars_5m(path)


def test_read_bars_5m_renames_casts_dedupes(tmp_path, cfg):
    path = _write_raw_parquet(tmp_path, naive=True)
    out = DP.read_bars_5m(path, ts_tz="UTC")
    assert list(out["symbol"]) == ["SYM01", "SYM02"]  # duplicate row dropped
    assert out["open"].dtype == np.float32
    assert out["trade_count"].dtype == np.int32
    assert str(out["ts_utc"].dtype).endswith("UTC]")
    assert (out["available_at"] == out["ts_utc"]).all()
    # value approximated from volume * typical price (section 7.1)
    row = out[out["symbol"] == "SYM01"].iloc[0]
    assert row["value"] == pytest.approx(500 * 1000.0, rel=1e-5)
    validate_table(out, get_contract("bars_5m"), "bars_5m")


def test_read_bars_5m_tz_aware_converts_to_utc(tmp_path, cfg):
    path = _write_raw_parquet(tmp_path, naive=False)
    out = DP.read_bars_5m(path)  # already aware: no ts_tz needed
    assert out["ts_utc"].dt.tz is not None
    assert (out["ts_utc"] == pd.Timestamp("2023-07-15 09:05:00", tz="UTC")).all()

# ---------------------------------------------------------------------------
# Session assignment across the 2022 DST change (section 2, G2)
# ---------------------------------------------------------------------------


def test_session_hours_reflect_dst_change(cfg):
    """Summer 2022 is UTC+4:30 (DST); summer 2023 is UTC+3:30 (abolished)."""
    bars = _all_bars(
        _bars_for("SYM01", date(2022, 6, 1), 1000.0, close_h="10:00"),
        _bars_for("SYM01", date(2023, 6, 1), 1000.0, close_h="10:00"),
    )
    sessions = C.build_sessions(bars, cfg)
    idx = sessions.set_index("session_date")
    assert idx.loc[date(2022, 6, 1)]["open_ts_utc"] == datetime(2022, 6, 1, 4, 30, tzinfo=UTC)
    assert idx.loc[date(2023, 6, 1)]["open_ts_utc"] == datetime(2023, 6, 1, 5, 30, tzinfo=UTC)


# ---------------------------------------------------------------------------
# No bar crosses a session boundary (sections 8.1, 12.3)
# ---------------------------------------------------------------------------


def test_clean_bars_assigns_tehran_session_dates(cfg):
    bars = _all_bars(_bars_for("SYM01", D1, 1000.0), _bars_for("SYM01", D2, 1000.0))
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg)
    assert set(clean["session_date"]) == {D1, D2}
    as_date = clean["ts_utc"].dt.tz_convert(C._tehran_tz()).dt.date
    assert (clean["session_date"] == as_date).all()


def test_no_clean_bar_crosses_a_session_boundary(cfg):
    bars = _all_bars(_bars_for("SYM01", D1, 1000.0), _bars_for("SYM01", D2, 1000.0))
    sessions = C.build_sessions(bars, cfg)
    assert len(DP.bars_outside_session(bars, sessions)) == 0


def test_bars_crossing_boundaries_are_flagged(cfg):
    bars = _all_bars(_bars_for("SYM01", D1, 1000.0), _bars_for("SYM01", D2, 1000.0))
    sessions = C.build_sessions(bars, cfg)
    # one bar ending 09:02 (started 08:57) spans the open
    straddle_open = _bars_for("SYM01", D1, 1000.0, open_h="08:57", close_h="09:02").tail(1)
    ends_late = _bars_for("SYM01", D1, 1000.0, open_h="12:28", close_h="12:33").tail(1)
    crosses_midnight = pd.DataFrame([{
        "symbol": "SYM01",
        "ts_utc": _tehran_utc(D2, "00:01"),
        "open": 1000.0, "high": 1000.0, "low": 1000.0, "close": 1000.0,
        "volume": 10.0, "value": 10000.0, "trade_count": 1, "is_tal": False,
    }])
    bad = _all_bars(bars, straddle_open, ends_late, crosses_midnight)
    flagged = DP.bars_outside_session(bad, sessions)
    assert len(flagged) == 3
    assert set(flagged["reason"]) >= {"straddles_open", "ends_after_close", "starts_before_open"}


# ---------------------------------------------------------------------------
# Band, lock flags and corporate-action detection (sections 6, 8.1)
# ---------------------------------------------------------------------------


def test_pinned_bar_sets_lock_flags(cfg):
    day1 = _bars_for("SYM01", D1, 1000.0)
    # ref = day1 VWAP 1000, band 5% (tse.band_pct_default), tick 1 -> hi = 1050
    day2 = _bars_for("SYM01", D2, 1050.0)
    bars = _all_bars(day1, day2)
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    d2 = clean[clean["session_date"] == D2]
    assert d2["locked_up"].all()
    assert not d2["locked_down"].any()
    sd = DP.build_symbol_days(clean, sessions, cfg)
    row = sd[sd["session_date"] == D2].iloc[0]
    assert row["lock_frac_up"] == 1.0
    assert bool(row["lock_up"]) is True
    assert bool(row["locked_up_window"]) is True


def test_ex_date_adjusted_return_stays_inside_band(cfg):
    """A known -10% ex-date gap: raw return breaches the band, adjusted does not."""
    bars = _all_bars(
        _bars_for("SYM01", D1, 1000.0),
        _bars_for("SYM01", D2, 900.0),
        _bars_for("SYM01", D3, 901.0),
    )
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    ex = DP.detect_ex_dates(clean, sessions, cfg, tick=1.0)
    ex1 = ex[ex["session_date"] == D1].iloc[0]
    ex2 = ex[ex["session_date"] == D2].iloc[0]
    ex3 = ex[ex["session_date"] == D3].iloc[0]
    assert bool(ex2["suspect_ex"]) is True
    assert ex1["adj_factor"] == pytest.approx(0.9)   # dates before the event are scaled
    assert ex2["adj_factor"] == pytest.approx(1.0)   # the event date stays raw
    assert bool(ex3["suspect_ex"]) is False
    assert ex3["adj_factor"] == pytest.approx(1.0)
    # backward adjustment: dates before the ex-date are scaled so the series
    # is continuous (adj price = raw x adj_factor, section 7.1)
    adj = clean.assign(adj=clean["close"] * clean["adj_factor"])
    by_adj = adj.groupby("session_date")["adj"].last()
    raw_close = clean.groupby("session_date")["close"].last()
    raw_r = raw_close[D2] / raw_close[D1] - 1.0
    adj_r = by_adj[D2] / by_adj[D1] - 1.0
    assert abs(raw_r) > cfg.tse.band_pct_default    # raw return breaches the band
    assert abs(adj_r) <= cfg.tse.band_pct_default   # adjusted return stays inside


# ---------------------------------------------------------------------------
# symbol_days aggregates (section 7.3)
# ---------------------------------------------------------------------------


def test_symbol_days_aggregates_match_manual_sums(cfg):
    frames = []
    for j, sym in enumerate(["A", "B", "C"]):
        for i, d in enumerate([D1, D2, D3, D4, D5]):
            frames.append(_bars_for(sym, d, 1000.0 + 50 * i + 10 * j,
                                    vol=100.0 * (i + 1) * (j + 2)))
    bars = _all_bars(*frames)
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    sd = DP.build_symbol_days(clean, sessions, cfg)
    assert len(sd) == 15
    for sym in ["A", "B", "C"]:
        for d in [D1, D2, D3, D4, D5]:
            sub = clean[(clean["symbol"] == sym) & (clean["session_date"] == d)]
            row = sd[(sd["symbol"] == sym) & (sd["session_date"] == d)].iloc[0]
            assert row["volume"] == pytest.approx(sub["volume"].sum(), rel=1e-5)
            assert row["value"] == pytest.approx(sub["value"].sum(), rel=1e-5)
            assert row["trade_count"] == pytest.approx(sub["trade_count"].sum(), rel=1e-5)
            assert row["n_bars"] == len(sub)
            assert row["open_raw"] == pytest.approx(sub["open"].iloc[0])
            assert row["close_last_raw"] == pytest.approx(sub["close"].iloc[-1])
            assert row["vwap_day"] == pytest.approx(
                sub["value"].sum() / sub["volume"].sum(), rel=1e-5)
            # exec window: bars ending 09:05 .. 10:15 (75 minutes after open)
            win = sub[sub["ts_utc"] <= _tehran_utc(d, "10:15")]
            assert row["exec_px"] == pytest.approx(
                win["value"].sum() / win["volume"].sum(), rel=1e-5)
            assert row["exec_value"] == pytest.approx(win["value"].sum(), rel=1e-4)
            assert bool(row["tradable"]) is True
            assert bool(row["halted"]) is False
            assert row["available_at_utc"] == _tehran_utc(d, "12:30")
            assert row["first_trade_ts_utc"] == sub["ts_utc"].iloc[0]


def test_halt_day_and_shortened_session(cfg):
    """SYM02 halts on day 2; SYM01 trades a shortened 09:00-10:00 session."""
    bars = _all_bars(
        _bars_for("SYM01", D1, 1000.0),
        _bars_for("SYM02", D1, 2000.0),
        _bars_for("SYM01", D2, 1010.0, close_h="10:00"),
    )
    sessions = C.build_sessions(bars, cfg)
    assert sessions.set_index("session_date").loc[D2]["close_ts_utc"] == _tehran_utc(D2, "10:00")
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    sd = DP.build_symbol_days(clean, sessions, cfg)
    halted = sd[(sd["symbol"] == "SYM02") & (sd["session_date"] == D2)].iloc[0]
    assert bool(halted["halted"]) is True
    assert bool(halted["tradable"]) is False
    assert halted["n_bars"] == 0
    assert np.isnan(halted["exec_px"])
    short = sd[(sd["symbol"] == "SYM01") & (sd["session_date"] == D2)].iloc[0]
    assert short["n_bars"] == 12                       # 09:05 .. 10:00
    assert short["available_at_utc"] == _tehran_utc(D2, "10:00")
    assert bool(short["halted"]) is False
    # both symbols present on day 1, so the grid starts there; SYM01 first bar
    assert sd["session_date"].min() == D1


def test_symbol_days_satisfies_contract(cfg):
    bars = _all_bars(_bars_for("A", D1, 1000.0), _bars_for("A", D2, 1010.0))
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    sd = DP.build_symbol_days(clean, sessions, cfg)
    validate_table(sd, get_contract("symbol_days"), "symbol_days")


# ---------------------------------------------------------------------------
# adv20_value: previous 20 sessions, never the current day (section 7.3)
# ---------------------------------------------------------------------------


def _adv20_bars():
    frames = []
    for i in range(25):
        d = D1 + timedelta(days=i)
        frames.append(_bars_for("A", d, 1000.0, vol=1000.0 + 100.0 * i))
    return _all_bars(*frames)


def _sd_from(bars, cfg):
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    return DP.build_symbol_days(clean, sessions, cfg)


def test_adv20_excludes_current_day(cfg):
    sd = _sd_from(_adv20_bars(), cfg).sort_values("session_date")
    totals = sd["value"].to_numpy(dtype=float)
    for i in range(20, 25):
        assert sd["adv20_value"].iloc[i] == pytest.approx(totals[i - 20:i].mean(), rel=1e-5)
    # doubling the current day's volume cannot move its own adv20
    doubled = _adv20_bars().copy()
    last_day = D1 + timedelta(days=24)
    m = doubled["ts_utc"].dt.tz_convert(C._tehran_tz()).dt.date == last_day
    doubled.loc[m, "value"] = doubled.loc[m, "value"] * 2.0
    doubled.loc[m, "volume"] = doubled.loc[m, "volume"] * 2.0
    sd2 = _sd_from(doubled, cfg).sort_values("session_date")
    assert sd2["adv20_value"].iloc[24] == pytest.approx(sd["adv20_value"].iloc[24], rel=1e-9)


def test_adv20_truncation_invariance(cfg):
    """G7: features computed on truncated data equal the full-sample values."""
    full = _adv20_bars()
    cut = D1 + timedelta(days=19)  # keep the first 20 sessions only
    keep = full["ts_utc"].dt.tz_convert(C._tehran_tz()).dt.date <= cut
    trunc = full[keep].reset_index(drop=True)
    sd_full = _sd_from(full, cfg)
    sd_trunc = _sd_from(trunc, cfg)
    assert list(sd_trunc["session_date"]) == sorted(sd_trunc["session_date"])
    merged = sd_trunc.merge(
        sd_full[["symbol", "session_date", "adv20_value", "exec_px"]],
        on=["symbol", "session_date"], suffixes=("_t", "_f"), validate="one_to_one")
    assert len(merged) == len(sd_trunc)
    assert np.allclose(merged["adv20_value_t"], merged["adv20_value_f"],
                       rtol=1e-5, equal_nan=True)
    assert np.allclose(merged["exec_px_t"], merged["exec_px_f"],
                       rtol=1e-5, equal_nan=True)


# ---------------------------------------------------------------------------
# macro_daily unit breaks (sections 7.4, 8.1)
# ---------------------------------------------------------------------------


def test_macro_unit_break_fires_on_x10_jump(cfg):
    dates = [D1 + timedelta(days=i) for i in range(5)]
    raw = pd.DataFrame({
        "date": dates,
        "gold_irr": [1000.0, 1010.0, 1020.0, 10200.0, 10250.0],  # x10 at D4
        "usd_irr": [50000.0] * 5,
    })
    sessions = pd.DataFrame({"session_date": dates, "is_trading_day": True})
    out = DP.build_macro_daily(raw, sessions, cfg)
    flags = dict(zip(out["date"], out["unit_ok"]))
    assert bool(flags[D1]) is True
    assert bool(flags[D4]) is False   # the x10 jump fails the ratio check (> 5)
    assert bool(flags[D5]) is True
    # macro observed on D is only usable at the NEXT decision time (G1, 8.1)
    assert out["available_at_utc"].iloc[0] == C.decision_ts(D2, cfg)
    validate_table(out, get_contract("macro_daily"), "macro_daily")


# ---------------------------------------------------------------------------
# Session envelope guard, TAL inference and the equal-weight index proxy
# (owner decisions 2026-10)
# ---------------------------------------------------------------------------


def test_enforce_session_envelope_drops_zero_volume_outside(cfg):
    """Zero-volume rows outside [preopen, TAL end] are dropped and counted."""
    good = _bars_for("SYM01", D1, 1000.0)  # 09:05 .. 12:30, volume > 0
    pre = _bars_for("SYM01", D1, 1000.0, open_h="06:05", close_h="06:15")
    late = _bars_for("SYM01", D1, 1000.0, open_h="17:05", close_h="17:15")
    for frame in (pre, late):
        frame["volume"] = 0.0
        frame["value"] = 0.0
    out, n_dropped = DP.enforce_session_envelope(_all_bars(good, pre, late), cfg)
    assert n_dropped == len(pre) + len(late)
    assert len(out) == len(good)


def test_enforce_session_envelope_stops_on_traded_outside(cfg):
    """G13: any volume>0 row outside the session stops the pipeline."""
    good = _bars_for("SYM01", D1, 1000.0)
    late = _bars_for("SYM01", D1, 1000.0, open_h="17:05", close_h="17:15")
    with pytest.raises(ValueError, match="volume>0"):
        DP.enforce_session_envelope(_all_bars(good, late), cfg)


def test_enforce_session_envelope_stops_on_thursday_trade(cfg):
    """(a): traded bars may only fall Sat-Wed."""
    thu = D1 + timedelta(days=5)  # D1 is Saturday
    assert thu.weekday() == 3
    bars = _bars_for("SYM01", thu, 1000.0)
    with pytest.raises(ValueError, match="Thu/Fri"):
        DP.enforce_session_envelope(bars, cfg)


def test_infer_tal_flags_from_config_clock(cfg):
    """Raw sources carry no is_tal: infer it from tal_start..tal_end (section 6)."""
    base = _bars_for("SYM01", D1, 1000.0)  # ends 09:05 .. 12:30
    tal = _bars_for("SYM01", D1, 1000.0, open_h="12:45", close_h="12:59")
    bars = _all_bars(base, tal)
    out = DP.infer_tal_flags(bars, cfg)
    assert int(out["is_tal"].sum()) == len(tal)
    assert set(out.loc[out["is_tal"], "ts_utc"]) == set(tal["ts_utc"])


def test_build_equal_weight_index_matches_mean_return(cfg):
    """No index source: an equal-weight basket of the stocks, marked proxy."""
    bars = _all_bars(
        _bars_for("A", D1, 1000.0), _bars_for("B", D1, 2000.0),
        _bars_for("A", D2, 1010.0), _bars_for("B", D2, 1990.0),  # +1% / -0.5%
    )
    sessions = C.build_sessions(bars, cfg)
    clean = DP.clean_bars(bars, sessions, cfg, tick=1.0)
    idx = DP.build_equal_weight_index(clean, cfg)
    assert set(idx["index_name"]) == {"equal_weight"}
    validate_table(idx, get_contract("index_bars_5m"), "index_bars_5m")
    first = idx.sort_values("ts_utc").iloc[0]
    assert first["close"] == pytest.approx(100.0)
    # first bar of day 2: 100 * (1 + mean(+1%, -0.5%)) = 100.25
    day2 = idx[idx["session_date"] == D2].sort_values("ts_utc").iloc[0]
    assert day2["close"] == pytest.approx(100.25, rel=1e-6)
