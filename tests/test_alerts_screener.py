"""Tests for live/alerts.py and live/screener.py.

Both modules exist to answer a question the existing quote-based code cannot.
The tests focus on what they refuse as much as what they return: no composite
score, no alert built on an unknown number, no silent exclusion.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from live import alerts as A
from live import screener as S

ROOT = Path(__file__).resolve().parent.parent
REAL = ROOT / "final_5min" / "فولاد.parquet"
UNIVERSE = ["فولاد", "عیار", "مارون"]


# --------------------------------------------------------------------------
# Rule validation
# --------------------------------------------------------------------------
def test_validate_rejects_an_unknown_kind():
    with pytest.raises(A.RuleError, match="نوع قاعده"):
        A.validate({"kind": "moon_phase", "symbol": "فولاد", "value": 1}, UNIVERSE)


def test_validate_rejects_a_symbol_outside_the_universe():
    with pytest.raises(A.RuleError, match="نماد"):
        A.validate({"kind": "price_above", "symbol": "دوغ", "value": 1000}, UNIVERSE)


def test_validate_rejects_a_non_numeric_value():
    with pytest.raises(A.RuleError, match="عدد"):
        A.validate({"kind": "price_above", "symbol": "فولاد", "value": "بالا"}, UNIVERSE)


def test_validate_rejects_a_negative_or_zero_value():
    with pytest.raises(A.RuleError, match="مثبت"):
        A.validate({"kind": "price_below", "symbol": "فولاد", "value": 0}, UNIVERSE)


def test_validate_rejects_a_percent_above_100():
    with pytest.raises(A.RuleError, match="درصد"):
        A.validate({"kind": "drawdown_below", "symbol": "فولاد", "value": 150}, UNIVERSE)


def test_validate_accepts_a_flag_kind_without_a_value():
    r = A.validate({"kind": "data_quality", "symbol": "فولاد"}, UNIVERSE)
    assert r.kind == "data_quality" and r.value is None


def test_validate_clamps_an_absurd_cooldown_to_the_default():
    r = A.validate({"kind": "price_above", "symbol": "فولاد", "value": 100,
                    "cooldown_h": 99999}, UNIVERSE)
    assert r.cooldown_h is None
    assert r.effective_cooldown == A.KINDS["price_above"]["cooldown_h"]


def test_every_kind_has_an_evaluator():
    assert set(A.KINDS) == set(A.EVALUATORS), "a rule kind without an evaluator is dead"


# --------------------------------------------------------------------------
# Evaluation — pure, no clock, no data
# --------------------------------------------------------------------------
def test_price_above_fires_only_above_the_threshold():
    rule = A.Rule("فولاد", "price_above", 1000)
    assert A.evaluate([rule], {"فولاد": {"last": 999}}) == []
    hit = A.evaluate([rule], {"فولاد": {"last": 1001}})
    assert len(hit) == 1
    assert hit[0].severity == "info"


def test_condition_broken_is_critical_and_says_it_is_the_users_own_rule():
    rule = A.Rule("فولاد", "condition_broken", 2380)
    hit = A.evaluate([rule], {"فولاد": {"last": 2000}})
    assert len(hit) == 1
    assert hit[0].severity == "critical"
    assert "تصمیم خودت" in hit[0].detail, "must not read as our recommendation"


def test_no_alert_text_uses_buy_or_sell_language():
    """The product's whole position is that it never says buy or sell.

    Disclaimers that *negate* a signal ("this is not a buy signal") are the point
    of the product and must not trip the check, so the banned phrases are the
    imperative and the affirmative ones only.
    """
    banned = ["خرید کنید", "بفروشید", "بخرید", "بفروش",
              "توصیه به خرید", "توصیه به فروش", "فرصت خرید", "سیگنال ورود"]
    snaps = {
        "فولاد": {"last": 5000, "drawdown": -0.5, "flat_share20": 0.9,
                  "integrity": "broken", "stale_days": 90},
        "عیار": {"last": 100, "drawdown": -0.9, "flat_share20": 0.95},
        "مارون": {"last": 10, "drawdown": -0.4, "flat_share20": 0.8},
    }
    rules = [A.Rule(s, k, 1000) for s in snaps for k in
             ("price_above", "price_below", "condition_broken", "drawdown_below",
              "data_quality", "liquidity_regime")]
    for alert in A.evaluate(rules, snaps):
        for phrase in banned:
            assert phrase not in alert.title + alert.detail


def test_drawdown_rule_reads_negative_drawdown_as_a_magnitude():
    rule = A.Rule("فولاد", "drawdown_below", 20)      # 20 %
    hit = A.evaluate([rule], {"فولاد": {"drawdown": -0.25}})
    assert len(hit) == 1
    assert hit[0].observed["drawdown_pct"] == pytest.approx(25.0)


def test_data_quality_stays_silent_when_the_data_is_fine():
    rule = A.Rule("فولاد", "data_quality")
    assert A.evaluate([rule], {"فولاد": {"integrity": "ok", "stale_days": 1}}) == []


def test_data_quality_fires_on_staleness():
    rule = A.Rule("فولاد", "data_quality")
    hit = A.evaluate([rule], {"فولاد": {"integrity": "ok", "stale_days": 30}})
    assert len(hit) == 1 and "30" in hit[0].detail


def test_a_rule_on_a_missing_value_does_not_fire():
    """Silence beats an alert built on an unknown number."""
    for kind, value in (("price_above", 10), ("drawdown_below", 5),
                        ("liquidity_regime", 5)):
        assert A.evaluate([A.Rule("فولاد", kind, value)], {"فولاد": {}}) == []


def test_a_symbol_without_a_snapshot_is_skipped():
    assert A.evaluate([A.Rule("فولاد", "price_above", 1)], {}) == []


# --------------------------------------------------------------------------
# Cooldown
# --------------------------------------------------------------------------
def test_cooldown_suppresses_a_repeat():
    rule = A.Rule("فولاد", "price_above", 100, cooldown_h=12)
    now = datetime(2026, 12, 9, 12, 0)
    first = A.evaluate([rule], {"فولاد": {"last": 200}}, now=now)
    assert len(first) == 1
    fp = first[0].fingerprint
    again = A.evaluate([rule], {"فولاد": {"last": 200}}, now=now + timedelta(hours=2),
                       last_fired={fp: now})
    assert again == [], "an alert that fires every poll is noise"


def test_cooldown_expires():
    rule = A.Rule("فولاد", "price_above", 100, cooldown_h=12)
    now = datetime(2026, 12, 9, 12, 0)
    alert = A.evaluate([rule], {"فولاد": {"last": 200}}, now=now)[0]
    later = A.evaluate([rule], {"فولاد": {"last": 200}},
                       now=now + timedelta(hours=13),
                       last_fired={alert.fingerprint: now})
    assert len(later) == 1


def test_fingerprint_is_stable_for_the_same_observation():
    a = A.Alert("فولاد", "price_above", "info", "t", "d", {"last": 100})
    b = A.Alert("فولاد", "price_above", "info", "other", "other", {"last": 100})
    assert a.fingerprint == b.fingerprint
    c = A.Alert("فولاد", "price_above", "info", "t", "d", {"last": 101})
    assert a.fingerprint != c.fingerprint


def test_alerts_sort_by_severity():
    rules = [A.Rule("فولاد", "price_above", 10),
             A.Rule("عیار", "condition_broken", 10_000),
             A.Rule("مارون", "price_below", 10_000)]
    snaps = {"فولاد": {"last": 50}, "عیار": {"last": 5}, "مارون": {"last": 5}}
    out = A.evaluate(rules, snaps)
    assert out[0].severity == "critical"
    assert [a.severity for a in out] == sorted([a.severity for a in out],
                                               key=lambda s: -A.SEVERITY[s])


def test_catalogue_lists_every_kind_for_the_ui():
    c = A.catalogue()
    assert set(c) == set(A.KINDS)
    assert all("label" in v and "description" in v for v in c.values())


def test_snapshot_from_an_empty_frame_has_no_price():
    snap = A.snapshot_from_frame("فولاد", pd.DataFrame(), stale_days=5)
    assert "last" not in snap
    assert snap["stale_days"] == 5


# --------------------------------------------------------------------------
# Screener
# --------------------------------------------------------------------------
def _row(**kw) -> dict:
    base = {"symbol": "X", "as_of": "2026-12-09", "close": 100.0,
            "ret": 0.01, "ret_5": 0.02, "ret_20": 0.05, "rsi14": 50.0,
            "adx14": 20.0, "di_spread": 1.0, "dist_sma20": 0.02,
            "dist_sma50": 0.03, "range_pos20": 0.5, "bb_width": 0.1,
            "bb_width_ratio": 1.0, "atr_pct": 0.03, "vol20": 0.25,
            "drawdown": -0.1, "volume_ratio20": 1.2, "flat_share20": 0.05,
            "traded_bar_ratio20": 0.95, "sessions": 500,
            "flat_recent5": 0.05, "flat_prior10": 0.05,
            "open_is_prev_close_share": 0.1}
    base.update(kw)
    return base


def test_screener_has_no_composite_score_column():
    """A 0-100 score invites 'buy the top one'. There is deliberately none."""
    rows = [_row(symbol="A"), _row(symbol="B")]
    out = S.screen(rows, preset="uptrend_confirmed")
    for item in out["items"]:
        assert "score" not in item
        assert not any(k.endswith("_score") for k in item)


def test_preset_filters_and_counts_exclusions_for_missing_data():
    rows = [_row(symbol="A", dist_sma50=0.05, adx14=30.0, volume_ratio20=1.4),
            _row(symbol="B", dist_sma50=None, adx14=30.0, volume_ratio20=1.4)]
    out = S.screen(rows, preset="uptrend_confirmed")
    assert out["counts"]["excluded_for_missing_data"] == 1
    assert [i["symbol"] for i in out["items"]] == ["A"]


def test_preset_carries_the_question_it_answers():
    out = S.screen([_row()], preset="coiled")
    assert out["question"] and "فشرده" in out["preset_label"]


def test_unknown_preset_is_rejected():
    with pytest.raises(ValueError, match="preset must be"):
        S.screen([_row()], preset="surely_win")


def test_sort_puts_nulls_last_regardless_of_direction():
    rows = [_row(symbol="A", ret_20=None), _row(symbol="B", ret_20=0.3),
            _row(symbol="C", ret_20=0.1)]
    asc = S.screen(rows, sort="ret_20", descending=False)["items"]
    assert [i["symbol"] for i in asc] == ["C", "B", "A"]
    desc = S.screen(rows, sort="ret_20", descending=True)["items"]
    assert [i["symbol"] for i in desc] == ["B", "C", "A"]


def test_every_response_carries_the_open_caveat():
    """The y2021 finding changes how a result must be read, so it travels."""
    out = S.screen([_row()], preset="near_high")
    assert "۲۰۲۱" in out["caveat"]


def test_liquidity_presets_compare_a_recent_window_to_the_prior_one():
    improving = S.screen([_row(flat_recent5=0.05, flat_prior10=0.20)],
                         preset="liquidity_improving")
    worsening = S.screen([_row(flat_recent5=0.40, flat_prior10=0.10)],
                         preset="liquidity_worsening")
    assert improving["counts"]["matched"] == 1
    assert worsening["counts"]["matched"] == 1


def test_summary_reports_advances_and_declines_without_predicting():
    rows = [_row(symbol="A", ret=0.02), _row(symbol="B", ret=-0.01),
            _row(symbol="C", ret=0.0)]
    s = S.summary(rows)
    assert s["advances"] == 1 and s["declines"] == 1 and s["unchanged"] == 1
    assert "پیش بینی" in s["notice"]


def test_preset_catalogue_is_callable_for_the_ui():
    ps = S.presets()
    assert len(ps) == len(S.PRESETS)
    assert all({"name", "label", "question"} <= set(p) for p in ps)


# --------------------------------------------------------------------------
# Real store
# --------------------------------------------------------------------------
@pytest.mark.skipif(not REAL.exists(), reason="real bar store not present")
def test_real_build_produces_one_row_per_symbol():
    rows, failures = S.build(["فولاد", "عیار"])
    assert {r["symbol"] for r in rows} == {"فولاد", "عیار"}
    assert failures == []
    for r in rows:
        assert r["sessions"] > 100
        assert r["as_of"]


@pytest.mark.skipif(not REAL.exists(), reason="real bar store not present")
def test_real_broken_file_is_reported_not_swallowed():
    rows, failures = S.build(["وزمین"])
    assert rows == []
    assert failures and failures[0]["symbol"] == "وزمین"


# ---------------------------------------------------------------------------
# Number formatting inside alert text
# ---------------------------------------------------------------------------
def test_large_thresholds_do_not_render_in_scientific_notation():
    """`f"{1e8:g}"` gives "1e+08" — a different-looking number from the one typed."""
    from live.alerts import Rule, evaluate

    alert = evaluate([Rule(symbol="عیار", kind="condition_broken", value=1e8)],
                     {"عیار": {"last": 676500.0}})[0]
    assert "e+08" not in alert.title + alert.detail
    assert "100,000,000" in alert.detail


def test_alert_numbers_group_thousands_and_drop_noise():
    from live.alerts import _n

    assert _n(1e8) == "100,000,000"
    assert _n(676500.0) == "676,500"
    assert _n(12.5) == "12.5"
    assert _n(0.1500) == "0.15"
    assert _n(None) == "None"
    assert _n(float("nan")) == "—"
