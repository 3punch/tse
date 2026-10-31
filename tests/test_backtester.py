"""P0.5 invariants — BLUEPRINT.md §8.9.

Every test builds a tiny synthetic world (2 stocks, 3 sessions, one gold
series) so the arithmetic can be checked by hand.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from tsegold import backtester as bt
from tsegold.config import Config

DATES = [date(2025, 1, 4), date(2025, 1, 5), date(2025, 1, 6)]  # Sat, Sun, Mon
TZ = "Asia/Tehran"


def _ts(d, hh, mm):
    return pd.Timestamp(d, tz=TZ).replace(hour=hh, minute=mm).tz_convert("UTC")


def make_world(prices: dict[str, list[float]], gold=(1000.0, 1010.0, 1020.0),
               band=0.03, pinned: dict | None = None, halted: set | None = None,
               bar_value=1.0e10):
    """Build sessions / bars / symbol_days / macro_daily for a 3-session world.

    ``prices`` maps symbol -> three daily closing prices (used for every bar,
    so tp == close and fills are exact).  ``pinned`` maps
    (symbol, day_index) -> "up" | "down" to force a limit-locked day.
    """
    halted = halted or set()
    pinned = pinned or {}
    sessions = pd.DataFrame([
        {"session_date": d, "is_trading_day": True,
         "preopen_ts_utc": _ts(d, 8, 45), "open_ts_utc": _ts(d, 9, 0),
         "close_ts_utc": _ts(d, 12, 30), "tal_start_ts_utc": pd.NaT,
         "tal_end_ts_utc": pd.NaT, "n_bars_expected": 5,
         "band_pct_default": band, "source": "data"}
        for d in DATES])

    bars, sdays = [], []
    for j, d in enumerate(DATES):
        for sym, series in prices.items():
            p = series[j]
            if (sym, j) in halted:
                sdays.append({"symbol": sym, "session_date": d, "tradable": False,
                              "halted": True, "close_ref": series[j - 1],
                              "in_universe": True, "value": 0.0, "volume": 0.0,
                              "available_at_utc": _ts(d, 12, 30)})
                continue
            lo, hi = p * (1 - band), p * (1 + band)
            state = pinned.get((sym, j))
            for k in range(5):
                o = h = l = c = p
                if state == "up":
                    o = h = l = c = hi
                elif state == "down":
                    o = h = l = c = lo
                bars.append({"symbol": sym, "ts_utc": _ts(d, 9, 0) + pd.Timedelta(minutes=15 * (k + 1)),
                             "open": o, "high": h, "low": l, "close": c,
                             "volume": bar_value / p, "trade_count": 10,
                             "value": bar_value, "value_is_approx": False,
                             "is_tal": False, "session_date": d, "ref_price": p,
                             "lo": lo, "hi": hi, "locked_up": state == "up",
                             "locked_down": state == "down", "adj_factor": 1.0})
            sdays.append({"symbol": sym, "session_date": d, "tradable": True,
                          "halted": False, "close_ref": p, "in_universe": True,
                          "value": bar_value * 5, "volume": 5 * bar_value / p,
                          "available_at_utc": _ts(d, 12, 30)})

    macro = pd.DataFrame([{"date": d, "gold_irr": g, "usd_irr": 500.0,
                           "available_at_utc": _ts(d, 12, 30), "unit_ok": True}
                          for d, g in zip(DATES, gold)])
    return (pd.DataFrame(bars), pd.DataFrame(sdays), pd.DataFrame(sessions), macro)


def cfg_zero_cost(**extra):
    ov = {
        "tse.fees.stock.buy": 0.0, "tse.fees.stock.sell": 0.0,
        "tse.fees.fund.buy": 0.0, "tse.fees.fund.sell": 0.0,
        "tse.fees.gold_coin_or_gram.buy": 0.0, "tse.fees.gold_coin_or_gram.sell": 0.0,
        "tse.fees.gold_coin_or_gram.half_spread": 0.0,
        "tse.fees.usd.buy": 0.0, "tse.fees.usd.sell": 0.0,
        "tse.fees.usd.half_spread": 0.0,
        "tse.slippage.base_bps": 0.0, "tse.slippage.range_coef": 0.0,
        "tse.proceeds_reusable_same_day": True,
        "assets.usd_tradable": False,
        "backtest.initial_wealth_rial": 1.0e9,
        "backtest.pessimism.cost_mult": 1.0,
        "backtest.pessimism.fill_mult": 1.0,
        "backtest.pessimism.latency_bars": 0,
        "backtest.pessimism.band_shift": 0.0,
    }
    ov.update(extra)
    return Config.load(overrides=ov)


def weights_for(day_weights: dict[int, dict[str, float]]):
    rows = []
    for j, wmap in day_weights.items():
        ts = _ts(DATES[j], 8, 30)
        for a, v in wmap.items():
            rows.append({"decision_ts": ts, "asset": a, "w_target": v})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------


def test_gold_only_keeps_wealth_gold_exactly_one():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]})
    w = weights_for({0: {"GOLD": 1.0}})
    _, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg_zero_cost())
    assert eq["wealth_gold"].iloc[-1] == pytest.approx(1.0, abs=1e-12)
    # rial wealth tracks gold: 1000 -> 1020 over the three sessions
    assert eq["wealth_rial"].iloc[-1] == pytest.approx(1.02e9, rel=1e-12)


def test_wealth_conservation_on_a_held_position():
    bars, sd, sess, macro = make_world({"A": [100.0, 110.0, 121.0]})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 1.0}})
    _, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    # 100 -> 110 -> 121 with no fees and no slippage
    assert eq["wealth_rial"].iloc[0] == pytest.approx(1.0e9, rel=1e-9)
    assert eq["wealth_rial"].iloc[1] == pytest.approx(1.1e9, rel=1e-9)
    assert eq["wealth_rial"].iloc[2] == pytest.approx(1.21e9, rel=1e-9)


def test_no_fill_when_the_bar_is_pinned_against_the_order():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]},
                                       pinned={("A", 0): "up"})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 1.0}})
    led, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    stock_rows = led[led["asset"] == "A"]
    assert (stock_rows["fill_status"] == "blocked_lock").all()
    # nothing bought: all wealth stays in cash
    assert eq["w_A"].iloc[0] == pytest.approx(0.0, abs=1e-12)
    assert eq["wealth_rial"].iloc[0] == pytest.approx(1.0e9, rel=1e-12)


def test_participation_cap_limits_each_bar():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]},
                                       bar_value=10_000.0)  # 5% cap -> 500 per bar
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 1.0}})
    led, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    stock = led[(led["asset"] == "A") & (led["side"] == "BUY")]
    assert len(stock) == 5
    assert stock["value"].max() <= 500.0 + 1e-6
    assert stock["value"].sum() == pytest.approx(2500.0)
    assert eq["w_A"].iloc[0] == pytest.approx(2500.0 / 1.0e9, rel=1e-9)


def test_cost_mult_doubles_fees_and_nothing_else():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]})
    base = {"tse.fees.stock.buy": 0.003, "tse.fees.stock.sell": 0.003}
    w = weights_for({0: {"A": 1.0}})
    _, eq1 = bt.run_backtest(w, bars, sd, macro, sess,
                             cfg_zero_cost(**base))
    _, eq2 = bt.run_backtest(w, bars, sd, macro, sess,
                             cfg_zero_cost(**base, **{"backtest.pessimism.cost_mult": 2.0}))
    assert eq2["cost_cum"].iloc[-1] == pytest.approx(2.0 * eq1["cost_cum"].iloc[-1], rel=1e-12)


def test_determinism():
    bars, sd, sess, macro = make_world({"A": [100.0, 103.0, 99.0], "B": [50.0, 49.0, 51.0]})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 0.5, "B": 0.5}, 1: {"A": 0.0, "B": 1.0}})
    l1, e1 = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    l2, e2 = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    pd.testing.assert_frame_equal(l1, l2)
    pd.testing.assert_frame_equal(e1, e2)


def test_same_day_cash_reuse_switch():
    """With reusable proceeds the rotation executes; with a lag it cannot."""
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]})
    w = weights_for({0: {"A": 1.0}, 1: {"GOLD": 1.0}})
    _, fast = bt.run_backtest(w, bars, sd, macro, sess,
                              cfg_zero_cost(**{"tse.proceeds_reusable_same_day": True}))
    _, slow = bt.run_backtest(w, bars, sd, macro, sess,
                              cfg_zero_cost(**{"tse.proceeds_reusable_same_day": False,
                                               "tse.cash_lag_days": 2}))
    assert fast["w_GOLD"].iloc[1] == pytest.approx(1.0, rel=1e-9)
    # the slow book sold but cannot buy until the lag elapses
    assert slow["w_GOLD"].iloc[1] == pytest.approx(0.0, abs=1e-12)
    assert slow["cash_pending"].iloc[1] > 0


def test_halted_stock_keeps_its_last_mark():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]},
                                       halted={("A", 2)})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 1.0}, 2: {"A": 0.0, "GOLD": 1.0}})
    led, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    last = led[(led["session_date"] == DATES[2]) & (led["asset"] == "A")]
    assert (last["fill_status"] == "halted").any()
    assert bool(last["stuck"].any())
    assert eq["w_A"].iloc[2] == pytest.approx(1.0, rel=1e-9)


def test_equal_weight_matches_hand_calculation():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0],
                                        "B": [200.0, 200.0, 200.0]})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 0.5, "B": 0.5}})
    _, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    assert eq["w_A"].iloc[0] == pytest.approx(0.5, rel=1e-9)
    assert eq["w_B"].iloc[0] == pytest.approx(0.5, rel=1e-9)
    assert eq["wealth_rial"].iloc[0] == pytest.approx(1.0e9, rel=1e-9)


def test_weights_must_sum_to_one():
    bars, sd, sess, macro = make_world({"A": [100.0, 100.0, 100.0]})
    w = weights_for({0: {"A": 0.5}})
    with pytest.raises(ValueError, match="sum to"):
        bt.run_backtest(w, bars, sd, macro, sess, cfg_zero_cost())


def test_ledger_explains_pnl():
    """wealth_rial - initial == position P&L - cost_cum, with exact fills."""
    bars, sd, sess, macro = make_world({"A": [100.0, 110.0, 120.0]})
    cfg = cfg_zero_cost()
    w = weights_for({0: {"A": 1.0}})
    led, eq = bt.run_backtest(w, bars, sd, macro, sess, cfg)
    pnl = eq["wealth_rial"].iloc[-1] - 1.0e9
    qty = led[led["side"] == "BUY"]["qty"].sum()
    price_pnl = qty * (120.0 - 100.0)
    assert pnl == pytest.approx(price_pnl - led["fee"].sum() - led["slippage_cost"].sum(),
                                rel=1e-9)
