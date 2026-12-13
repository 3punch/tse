"""
test_trading_5m.py — Unit Testهای سیستم ۵-دقیقه ای (ضد Regression).
=======================================================================
قابل اجرا با pytest یا مستقیم:  python test_trading_5m.py

پوشش:
  ۱. نرمال سازی وزن ها (جمع=۱، بافر نقد، سقف هر دارایی)
  ۲. محدودیت قیمت محدود (Damaneh Nosan)
  ۳. کنترل Turnover (استیکی + Switch-Gap)
  ۴. عدم Look-Ahead در skor ترکیبی و مدولاسیون رژیم
  ۵. لایهٔ ریسک (DrawdownGuard / VolTarget / TrailingStop / Overlay)
  ۶. ریاضیات هزینه (turnover cost / gap penalty)
  ۷. تأخیر اجرا ۱ باره در بک تست + خروجی risk overlay

همهٔ داده ها مصنوعی اند → بدون وابستگی به فایل های واقعی و سریع.
"""
from __future__ import annotations

import sys
import traceback
from typing import Dict

import numpy as np
import pandas as pd

import config_5m as C

# دادهٔ مصنوعی کوچک — قبل از import بقیهٔ ماژول ها universe را ست می کنیم
SYMS = ["سهم۱", "سهم۲", "سهم۳"]
C.populate_universe(SYMS)

import backtester as bt              # noqa: E402
import data_preprocessing as dp      # noqa: E402
import feature_engineering as fe      # noqa: E402
import model_training as mt          # noqa: E402
import portfolio_allocator as pa     # noqa: E402
from risk_5m import (DrawdownGuard, RiskOverlay5M,  # noqa: E402
                     TrailingStopLoss, VolTarget)

DT = pd.Timestamp("2024-06-01 10:00")


# ---------------------------------------------------------------------------
# کمک ساز های دادهٔ مصنوعی
# ---------------------------------------------------------------------------
def _limits(n: int = 3, flags: Dict[str, bool] | None = None):
    """فریم up/down limit با ستون سهم ها و index=[DT]. flags: {sym: 'up'|'down'}"""
    flags = flags or {}
    up = pd.DataFrame({s: [flags.get(s) == "up"] for s in SYMS}, index=[DT])
    dn = pd.DataFrame({s: [flags.get(s) == "down"] for s in SYMS}, index=[DT])
    return up, dn


def _fake_scores_row(vals: Dict[str, float]) -> pd.Series:
    return pd.Series({s: float(vals.get(s, 0.0)) for s in SYMS}, dtype=float)


def _mk_small_data(n: int = 60):
    """دادهٔ مصنوعی کوچک بک تست: سهم۱ در بار ۳۰ ناگهان +۱۰٪ می شود."""
    idx = pd.date_range("2024-06-01 09:00", periods=n, freq="5min")
    rng = np.random.default_rng(7)
    base = rng.normal(0.0, 0.001, (n, len(SYMS)))
    px = pd.DataFrame(100.0 * np.cumprod(1.0 + base, axis=0),
                      index=idx, columns=SYMS)
    px.iloc[30:, 0] *= 1.10                      # جهش سهم۱ در بار ۳۰
    ret = px.pct_change().fillna(0.0)
    macro = pd.DataFrame({"GOLD": np.full(n, 100.0),
                          "USD": np.full(n, 50.0)}, index=idx)
    up = pd.DataFrame(False, index=idx, columns=SYMS)
    dn = pd.DataFrame(False, index=idx, columns=SYMS)
    vol = pd.DataFrame(1.0, index=idx, columns=SYMS)
    return {"px": px, "ret": ret, "up_limit": up, "down_limit": dn,
            "volume": vol, "macro": macro, "cal": idx}


def _mk_scores_idx(idx: pd.DatetimeIndex, flip_at: int = 15) -> pd.DataFrame:
    """قبل از flip_at سهم۲ برتر؛ بعد سهم۱ (برای رصد تأخیر اجرا)."""
    s = pd.DataFrame(0.0, index=idx, columns=SYMS)
    s.iloc[:flip_at, SYMS.index("سهم۲")] = 1.0
    s.iloc[flip_at:, SYMS.index("سهم۱")] = 1.0
    return s


# ---------------------------------------------------------------------------
# ۱. نرمال سازی وزن ها
# ---------------------------------------------------------------------------
def test_normalize_weights():
    w = pa._normalize_weights({"سهم۱": 0.5, "سهم۲": 0.5, "CASH": 0.0},
                              cash_buffer=0.05, max_per_asset=1.0)
    assert abs(sum(w.values()) - 1.0) < 1e-9, w
    assert all(v >= -1e-12 for v in w.values())
    assert w["CASH"] >= 0.05 - 1e-12
    assert abs(w["سهم۱"] - 0.475) < 1e-9 and abs(w["سهم۲"] - 0.475) < 1e-9

    # ورودی تماماً نقد → پخش با بافر
    w2 = pa._normalize_weights({"CASH": 1.0}, cash_buffer=0.05, max_per_asset=1.0)
    assert abs(sum(w2.values()) - 1.0) < 1e-9
    assert w2["CASH"] >= 0.05 - 1e-12

    # سقف هر دارایی رعایت شود
    w3 = pa._normalize_weights({"سهم۱": 1.0}, cash_buffer=0.05, max_per_asset=0.4)
    assert w3["سهم۱"] <= 0.4 + 1e-9, w3
    assert abs(sum(w3.values()) - 1.0) < 1e-9


# ---------------------------------------------------------------------------
# ۲. محدودیت قیمت محدود (Damaneh Nosan)
# ---------------------------------------------------------------------------
def test_price_limit_constraints():
    up, dn = _limits(flags={"سهم۱": "up", "سهم۲": "down"})
    w = {"سهم۱": 0.6, "سهم۲": 0.3, "سهم۳": 0.0, "GOLD": 0.0,
         "USD": 0.0, "CASH": 0.1}
    out = pa._apply_price_limit_constraints(w, up, dn, DT)
    assert out["سهم۱"] < w["سهم۱"]          # سقف → کاهش وزن خرید
    assert out["سهم۲"] == w["سهم۲"]          # کف → قفل (فروش ممنوع، حفظ وزن)
    # تخصیص نهایی جمعش ۱ می ماند
    w_final = pa.allocate_weights(
        _fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.9}),
        (0.33, 0.34, 0.33), DT, up, dn, pd.DataFrame(), mode="all-in")
    assert abs(sum(w_final.values()) - 1.0) < 1e-9, w_final


# ---------------------------------------------------------------------------
# ۳. حالت All-in
# ---------------------------------------------------------------------------
def test_allin_single_stock():
    up, dn = _limits()
    w = pa.allocate_weights(_fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.5}),
                            (0.33, 0.34, 0.33), DT, up, dn, pd.DataFrame(),
                            mode="all-in")
    assert w["سهم۱"] > 0.9, w
    assert w["CASH"] >= 0.05 - 1e-12
    assert abs(sum(w.values()) - 1.0) < 1e-9
    assert w["سهم۲"] == 0.0  # فقط برترین در حالت all-in


# ---------------------------------------------------------------------------
# ۴. Switch-Gap: جلوگیری از چرخش بین سهم های هم تراز
# ---------------------------------------------------------------------------
def test_allocator_switch_gap():
    up, dn = _limits()
    # سهم نگه داشته شده (سهم۲ = 0.95) تقریباً هم تراز برترین (سهم۱ = 1.0)
    w_prev = {"سهم۱": 0.0, "سهم۲": 0.95, "سهم۳": 0.0,
              "GOLD": 0.0, "USD": 0.0, "CASH": 0.05}
    row = _fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.95})

    w_stay = pa.allocate_weights(row, (0.33, 0.34, 0.33), DT, up, dn,
                                 pd.DataFrame(), mode="all-in",
                                 w_prev=w_prev, switch_gap=0.30)
    assert w_stay["سهم۲"] > 0.9, "switch_gap باید مانع جابه جایی شود"

    # بدون switch_gap یا اختلاف زیاد → جابه جایی
    w_switch = pa.allocate_weights(row, (0.33, 0.34, 0.33), DT, up, dn,
                                   pd.DataFrame(), mode="all-in",
                                   w_prev=w_prev, switch_gap=0.0)
    assert w_switch["سهم۱"] > 0.9, "با switch_gap=0 باید به برترین جابه جا شود"

    # اختلاف زیاد با gap معمولی → جابه جایی
    row2 = _fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.4})
    w_far = pa.allocate_weights(row2, (0.33, 0.34, 0.33), DT, up, dn,
                                pd.DataFrame(), mode="all-in",
                                w_prev=w_prev, switch_gap=0.30)
    assert w_far["سهم۱"] > 0.9


# ---------------------------------------------------------------------------
# ۵. کنترل Turnover در allocate_walkforward (استیکی)
# ---------------------------------------------------------------------------
def test_allocator_turnover_threshold():
    idx = pd.date_range("2024-06-03 09:00", periods=4, freq="5min")
    up = pd.DataFrame(False, index=idx, columns=SYMS)
    dn = pd.DataFrame(False, index=idx, columns=SYMS)
    # تغییر جزئی اسکور ها در هر نوبت (کمتر از آستانهٔ چرخش)
    scores = pd.DataFrame({"سهم۱": [0.90, 0.93, 0.96, 0.99],
                           "سهم۲": [0.10, 0.12, 0.14, 0.16],
                           "سهم۳": [0.05, 0.05, 0.05, 0.05]}, index=idx)

    W_sticky = pa.allocate_walkforward(scores, None, up, dn, pd.DataFrame(),
                                       mode="top-k", rebalance_threshold=0.10)
    d_sticky = (W_sticky.iloc[0] - W_sticky.iloc[1]).abs().max()
    assert d_sticky < 1e-9, f"آستانهٔ چرخش باید سبد را ثابت نگه دارد (d={d_sticky})"

    W_free = pa.allocate_walkforward(scores, None, up, dn, pd.DataFrame(),
                                     mode="top-k", rebalance_threshold=0.0)
    d_free = (W_free.iloc[0] - W_free.iloc[1]).abs().max()
    assert d_free > 1e-6, "بدون آستانه، وزن ها باید تغییر کنند"
    # جمع هر سطر همی شه ۱
    assert abs(W_sticky.sum(axis=1) - 1.0).max() < 1e-9


# ---------------------------------------------------------------------------
# ۶. عدم Look-Ahead در skor ترکیبی (پرت کردن دادهٔ آینده نباید گذشته را عوض کند)
# ---------------------------------------------------------------------------
def test_composite_score_no_lookahead():
    n, t0 = 200, 120
    rng = np.random.default_rng(3)
    idx = pd.date_range("2024-05-01 09:00", periods=n, freq="5min")
    data = {s: rng.normal(0.001, 0.01, n) for s in SYMS}
    X = pd.DataFrame(index=idx)
    for s in SYMS:
        X[f"{s}_ret_60"] = data[s]
        X[f"{s}_mom_vol_adj_60"] = data[s] * 0.5
        X[f"{s}_rel_strength_mom20"] = data[s] * 0.8
        X[f"{s}_vol_240"] = np.abs(data[s]) * 10
        X[f"{s}_is_up_limit"] = 0.0
        X[f"{s}_is_down_limit"] = 0.0
    X["news_sentiment_smooth_60"] = rng.normal(0, 0.1, n)
    y = pd.DataFrame(0.0, index=idx, columns=SYMS)

    s1 = mt.composite_stock_score(X, y, SYMS, lookback=60)

    # تخریب عمدی داده ها از t0 به بعد
    X2 = X.copy()
    X2.iloc[t0:] = X2.iloc[t0:] * 50.0 + 100.0
    X2.iloc[t0:, X2.columns.get_loc("news_sentiment_smooth_60")] = -99.0
    s2 = mt.composite_stock_score(X2, y, SYMS, lookback=60)

    pd.testing.assert_frame_equal(s1.iloc[:t0], s2.iloc[:t0],
                                  check_exact=False, atol=1e-12)
    # و تغییر داده باید آشکارا در آینده اثر بگذارد (اعتبارسنجی دستکاری)
    assert not np.allclose(s1.iloc[t0 + 70:].values,
                           s2.iloc[t0 + 70:].values)


# ---------------------------------------------------------------------------
# ۷. مدولاسیون رژیم (bear با اعتماد بالا → نصف شدن skor)
# ---------------------------------------------------------------------------
def test_regime_modulation():
    idx = pd.date_range("2024-06-01 09:00", periods=4, freq="5min")
    scores = pd.DataFrame(1.0, index=idx, columns=SYMS)
    rp = pd.DataFrame({
        "p_bear":  [0.90, 0.34, 0.05, 0.45],
        "p_neutral": [0.05, 0.33, 0.10, 0.30],
        "p_bull":  [0.05, 0.33, 0.85, 0.25]}, index=idx)
    out = mt.apply_regime_modulation(scores, rp)
    assert out.iloc[0].eq(0.5).all(), "رژیم نزولی با اعتماد بالا باید نصف شود"
    assert out.iloc[1].eq(1.0).all(), "خنثی نباید تغییر کند"
    assert out.iloc[2].eq(1.0).all(), "صعودی نباید تغییر کند"
    assert out.iloc[3].eq(1.0).all(), "نزولی کم اعتماد نباید تغییر کند"
    # None → بدون تغییر
    assert mt.apply_regime_modulation(scores, None).equals(scores)


# ---------------------------------------------------------------------------
# ۸. ریاضیات هزینه (turnover cost / gap penalty)
# ---------------------------------------------------------------------------
def test_cost_math():
    assets = SYMS + ["GOLD", "USD", "CASH"]
    w0 = {"سهم۱": 0.0, "سهم۲": 0.5, "سهم۳": 0.0,
          "GOLD": 0.0, "USD": 0.0, "CASH": 0.5}
    w1 = {"سهم۱": 0.10, "سهم۲": 0.49, "سهم۳": 0.0,   # ۰.۱۰ > ۰.۰۲ و ۰.۰۱ < ۰.۰۲
          "GOLD": 0.0, "USD": 0.0, "CASH": 0.4}
    cost = bt._turnover_cost(w0, w1, assets, cost_multiplier=1.0)
    # فقط سهم۱ شمرده می شود: 0.10 * (0.00438 + 0.0030)
    assert abs(cost - 0.10 * (0.00438 + 0.0030)) < 1e-12, cost

    # تغییرات زیر ۲٪ هزینه ندارند
    w2 = dict(w0); w2["سهم۲"] = 0.495
    assert bt._turnover_cost(w0, w2, assets) == 0.0

    # gap penalty: سهم ۱۰۰٪ → 0.002 ؛ طلا → 0.001
    assert abs(bt._gap_penalty({"سهم۱": 1.0, "CASH": 0.0}, assets) - 0.002) < 1e-12
    assert abs(bt._gap_penalty({"GOLD": 1.0}, assets) - 0.001) < 1e-12
    assert bt._gap_penalty({"CASH": 1.0}, assets) == 0.0
    # ضریب هزینه
    assert abs(bt._turnover_cost(w0, w1, assets, 1.5) - 1.5 * bt._turnover_cost(w0, w1, assets)) < 1e-12


# ---------------------------------------------------------------------------
# ۹. لایهٔ ریسک
# ---------------------------------------------------------------------------
def test_drawdown_guard():
    g = DrawdownGuard(max_dd=0.20, scale=0.5)
    assert g.update(100.0) == 1.0
    assert g.update(79.0) == 0.5 and g.active
    assert g.update(95.0) == 1.0 and not g.active


def test_vol_target():
    vt = VolTarget(target=0.30, window=60)
    rng = np.random.default_rng(1)
    assert vt.scale(pd.Series(rng.normal(0, 0.0005, 60))) == 1.0
    hi = vt.scale(pd.Series(rng.normal(0, 0.02, 60)))
    assert hi < 1.0


def test_trailing_stop_loss():
    ts = TrailingStopLoss(stop_pct=0.08)
    assert ts.update("سهم۱", 100.0, True) is True
    assert ts.update("سهم۱", 93.0, True) is True       # -7% → می ماند
    assert ts.update("سهم۱", 91.0, True) is False      # -9% → استاپ
    ts.reset("سهم۱")
    assert ts.update("سهم۱", 91.0, False) is False     # خارج از سبد → ریست


def test_risk_overlay():
    ro = RiskOverlay5M(stop_loss_pct=0.08, vol_target=9.9, max_dd=0.99)
    w = {"سهم۱": 0.5, "سهم۲": 0.4, "GOLD": 0.0, "USD": 0.0, "CASH": 0.1}
    ro.stop_loss.high_watermark = {"سهم۱": 100.0}
    prices = {"سهم۱": 90.0, "سهم۲": 90.0}       # سهم۱ از HWM حدود ۱۰٪ پایین
    rets = pd.Series(np.random.default_rng(0).normal(0, 0.001, 100))
    wf, info = ro.apply(w, prices, rets, equity_now=100.0)
    assert "سهم۱" in info["stop_loss_hit"] and wf["سهم۱"] == 0.0
    assert abs(sum(wf.values()) - 1.0) < 1e-9 and all(v >= 0 for v in wf.values())

    # حالت غیرفعال → عبور بدون تغییر
    ro_off = RiskOverlay5M(enabled=False)
    wf2, info2 = ro_off.apply(w, prices, rets, equity_now=50.0)
    assert wf2 == w and info2["combined_scale"] == 1.0


# ---------------------------------------------------------------------------
# ۱۰. بک تست: تأخیر اجرا ۱ باره + اتصال risk overlay
# ---------------------------------------------------------------------------
def test_backtest_execution_delay_and_risk():
    n, flip = 60, 15
    data = _mk_small_data(n)
    idx = data["cal"]
    scores = _mk_scores_idx(idx, flip_at=flip)

    res = bt.run_backtest(data, scores, None, years=[2024],
                          mode="auto", top_k=3,
                          rebalance_bars=1, rebalance_threshold=0.0,
                          use_risk=False, freeze_prob=0.0)
    w = res["weights"]

    # سیگنال در بار flip → اعمال از بار flip+1 (تأخیر ۱ باره، ضد لو-ره)
    assert w.loc[idx[flip], "سهم۱"] == 0.0, "نباید هنوز وارد شده باشد"
    assert w.loc[idx[flip], "سهم۲"] > 0.5, "باید هنوز سهم قبلی را نگه داشته باشد"
    assert w.loc[idx[flip + 1], "سهم۱"] > 0.5, "سیگنال باید ۱ بار بعد اعمال شود"

    s = res["stats"]
    for k in ["cum_pct", "sharpe", "maxdd_pct", "total_cost_pct",
              "n_rebalances", "n_stop_events", "use_risk"]:
        assert k in s, f"کلید {k} در stats نیست"
    assert s["total_cost_pct"] > 0.0, "جابه جایی وزن باید هزینه داشته باشد"
    assert s["n_rebalances"] >= 50, "rebalance_bars=1 یعنی هر نوبت"
    assert s["use_risk"] is False
    assert res["risk"].empty, "بدون use_risk نباید رویداد ریسکی ثبت شود"
    # equity مرتب و بدون NaN
    assert res["equity"].index.is_monotonic_increasing
    assert res["equity"].notna().all()

    # --- همان بک تست با لایهٔ ریسک ---
    res2 = bt.run_backtest(data, scores, None, years=[2024],
                           mode="auto", top_k=3,
                           rebalance_bars=1, rebalance_threshold=0.0,
                           use_risk=True, freeze_prob=0.0)
    assert res2["stats"]["use_risk"] is True
    assert not res2["risk"].empty, "باید رویداد ریسک ثبت شود"
    assert "combined_scale" in res2["risk"].columns
    assert "stop_loss_hit" in res2["risk"].columns
    # جهش +۱۰٪ استاپ ندارد (افت از اوج < ۸٪)
    assert res2["stats"]["n_stop_events"] == 0


# ---------------------------------------------------------------------------
# ۱۱. فاز ۲ — برچسب Triple Barrier (سقف بالا/پایین/زمانی)
# ---------------------------------------------------------------------------
def test_triple_barrier_labels():
    n = 200
    idx = pd.date_range("2024-06-01 09:00", periods=n, freq="5min")

    # A: اول +۳.۵٪ (بار ۳) بعد افت تا −۱.۵٪ (هرگز −۲٪ نمی شود) → upper-first = 1
    a = np.full(n, 100.0)
    a[1:6] = [101.0, 102.0, 103.5, 103.0, 102.5]
    a[6:] = 98.5
    # B: اول −۲.۵٪ (بار ۲) بعد رشد +۴٪ → lower-first = 0
    b = np.full(n, 100.0)
    b[1] = 99.5
    b[2:10] = 97.5
    b[10:] = 104.0
    # C: تخت → هیچ سقفی نمی خورد → سقف زمانی = 0
    c = np.full(n, 100.0)

    px = pd.DataFrame({"A": a, "B": b, "C": c}, index=idx)
    lab = fe.make_triple_barrier_labels(px, ["A", "B", "C"],
                                        upper=0.03, lower=0.02, max_h=40)
    assert lab["A"].iloc[0] == 1.0, "سقف بالا باید زودتر از پایین لمس شود"
    assert lab["B"].iloc[0] == 0.0, "سقف پایین باید اول لمس شود"
    assert lab["C"].iloc[0] == 0.0, "بدون برخورد → سقف زمانی = 0"
    # آخرین max_h نوبت: پنجرهٔ کامل ندارد → NaN
    assert lab.iloc[-40:].isna().all().all(), "آخرین ۴۰ نوبت باید NaN باشد"
    assert lab.iloc[:160].notna().all().all(), "پنجرهٔ کامل باید برچسب داشته باشد"
    # فقط مقادیر {0, 1, NaN}
    assert set(np.unique(lab.dropna().values)) <= {0.0, 1.0}


def test_triple_barrier_no_lookahead():
    """پرت کردن دادهٔ فراتر از پنجرهٔ زمانی نباید برچسب را عوض کند؛
    دستکاری داخل پنجره باید برچسب همان نوبت را عوض کند (اعتبارسنجی)."""
    n, max_h, t0 = 300, 40, 150
    idx = pd.date_range("2024-06-01 09:00", periods=n, freq="5min")
    p = np.full(n, 100.0)
    p[t0 - 2 * max_h + 10] = 104.0        # ضربهٔ مثبت در منطقهٔ اولیه (برچسب ۱)
    px = pd.DataFrame({"S": p}, index=idx)

    lab1 = fe.make_triple_barrier_labels(px, ["S"], upper=0.03,
                                         lower=0.02, max_h=max_h)
    # تخریب کاملاً بعد از پنجرهٔ t0 (از t0+max_h+5 به بعد)
    px2 = px.copy()
    px2.iloc[t0 + max_h + 5:] = 50.0
    lab2 = fe.make_triple_barrier_labels(px2, ["S"], upper=0.03,
                                         lower=0.02, max_h=max_h)
    pd.testing.assert_series_equal(lab1["S"].iloc[:t0 - max_h],
                                   lab2["S"].iloc[:t0 - max_h],
                                   check_names=False)
    # اعتبارسنجی: پنجرهٔ اولیه واقعاً برچسب ۱ تولید می کند (نه اینکه همه صفر باشند)
    assert lab1["S"].iloc[:t0 - max_h].max() == 1.0

    # اعتبارسنجی ۲: رشد +۴٪ در پنجرهٔ t0 → ۱ ؛ سقوطِ قبل از آن → ۰
    px4 = px.copy()
    px4.iloc[t0 + 5, 0] = 104.0
    px5 = px4.copy()
    px5.iloc[t0 + 3, 0] = 89.0
    lab4 = fe.make_triple_barrier_labels(px4, ["S"], upper=0.03,
                                         lower=0.02, max_h=max_h)
    lab5 = fe.make_triple_barrier_labels(px5, ["S"], upper=0.03,
                                         lower=0.02, max_h=max_h)
    assert lab4["S"].iloc[t0] == 1.0
    assert lab5["S"].iloc[t0] == 0.0, "سقوط در پنجره باید سقف پایین را فعال کند"


# ---------------------------------------------------------------------------
# ۱۲. فاز ۲ — ویژگی های Smart-Money / میکروساختار
# ---------------------------------------------------------------------------
def test_microstructure_features():
    n = 400
    idx = pd.date_range("2024-06-01 09:00", periods=n, freq="5min")
    c = np.linspace(100.0, 110.0, n)
    high = np.where(np.arange(n) < 200, c, c + 2.0)      # نیمهٔ اول: close=high
    low = np.where(np.arange(n) < 200, c - 2.0, c)        # نیمهٔ دوم: close=low
    vol = np.full(n, 1000.0)
    df = pd.DataFrame({
        "Close": c, "High": high, "Low": low, "Volume": vol,
        "ret_5m": np.concatenate([[0.0], np.diff(c) / c[:-1]]),
        "is_up_limit": False, "is_down_limit": False,
    }, index=idx)

    f = fe._per_stock_features(df, "X")
    # نیمهٔ اول: خریدار غالب (close در سقف دامنه) → فشار خرید و جریان پول مثبت
    assert f["X_buy_pressure_12"].iloc[100] > 0.9
    assert f["X_net_flow_3"].iloc[100] > 0.9
    assert f["X_buyer_seller_ratio"].iloc[100] > 5.0
    # نیمهٔ دوم: فروشنده غالب → جریان پول منفی
    assert f["X_net_flow_3"].iloc[300] < -0.9
    assert f["X_buy_pressure_12"].iloc[300] < 0.1
    # ورود پول (ریال) در نیمهٔ خریدارمحور مثبت و مالی
    assert f["X_real_inflow_12"].iloc[150] > 0
    assert np.isfinite(f["X_real_inflow_12"].iloc[12:]).all()
    # نقدشوندگی و فشار صف بعد از warm-up تعریف شده اند
    assert f["X_turnover_value_312"].iloc[-1] > 0
    assert abs(f["X_queue_pressure_240"].iloc[-1]) <= 1.0 + 1e-9



# ---------------------------------------------------------------------------
# ۱۳. فاز ۲ — مسیریابی ریسک-آف به طلا/دلار (تخصیص چند-دارایی)
# ---------------------------------------------------------------------------
def test_gold_routing_bear_regime():
    up, dn = _limits()
    row = _fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.5, "سهم۳": 0.1})

    # رژیم نزولیِ مطمئن → صفر سهام؛ کل ریسک-آف (۷۰٪ طلا، ۱۵٪ دلار، ۱۵٪ نقد)
    w = pa.allocate_weights(row, (0.90, 0.08, 0.02), DT, up, dn,
                            pd.DataFrame(), mode="auto")
    assert w["سهم۱"] == 0.0 and w["سهم۲"] == 0.0 and w["سهم۳"] == 0.0
    assert abs(w["GOLD"] - 0.70 * 0.95) < 1e-9, w
    assert abs(w["USD"] - 0.15 * 0.95) < 1e-9, w
    assert abs(w["CASH"] - (0.05 + 0.15 * 0.95)) < 1e-9, w
    assert abs(sum(w.values()) - 1.0) < 1e-9

    # رژیم صعودیِ مطمئن → صفر طلا؛ همه در سهام
    w_bull = pa.allocate_weights(row, (0.05, 0.10, 0.85), DT, up, dn,
                                 pd.DataFrame(), mode="auto")
    assert w_bull["GOLD"] == 0.0 and w_bull["USD"] == 0.0
    assert w_bull["سهم۱"] > 0.5
    assert abs(sum(w_bull.values()) - 1.0) < 1e-9

    # «خنثیِ پر-ریسک» (p_bear > p_bull حتی با p_neutral بالا) → سهم کم، طلا زیاد
    w_rn = pa.allocate_weights(row, (0.45, 0.45, 0.10), DT, up, dn,
                               pd.DataFrame(), mode="auto")
    eq = w_rn["سهم۱"] + w_rn["سهم۲"] + w_rn["سهم۳"]
    assert eq < 0.30 + 1e-9, "خنثیِ پر-ریسک باید اکثریت را به ریسک-آف ببرد"
    assert w_rn["GOLD"] > 0.40, w_rn
    assert abs(sum(w_rn.values()) - 1.0) < 1e-9

    # رژیم خنثیِ متوازن (پیش فرض) → ۱۰۰٪ سهام (رفتار قبل از فاز ۲ حفظ شود)
    w_def = pa.allocate_weights(row, (0.33, 0.34, 0.33), DT, up, dn,
                                pd.DataFrame(), mode="auto")
    assert w_def["GOLD"] == 0.0
    assert w_def["سهم۱"] + w_def["سهم۲"] + w_def["سهم۳"] > 0.9


def test_risk_off_fraction_formula():
    assert pa.risk_off_equity_fraction((0.90, 0.08, 0.02)) == 0.0
    assert pa.risk_off_equity_fraction((0.02, 0.10, 0.88)) == 1.0
    assert pa.risk_off_equity_fraction((0.33, 0.34, 0.33)) == 1.0   # برابر → بدون تخفیف
    # حساسیت صریح: 1 − 0.45/0.50
    f = pa.risk_off_equity_fraction((0.55, 0.35, 0.10), sensitivity=0.5)
    assert abs(f - 0.10) < 1e-9
    # حساسیت پیش فرض از config (برندهٔ sweep فاز ۲ = 0.35): 1 − 0.45/0.35 → صفر
    assert pa.risk_off_equity_fraction((0.55, 0.35, 0.10)) == 0.0


# ---------------------------------------------------------------------------
# ۱۴. فاز ۲ — فیلتر نقدشوندگی پیش از رتبه بندی
# ---------------------------------------------------------------------------
def test_liquidity_filter():
    up, dn = _limits()
    row = _fake_scores_row({"سهم۱": 1.0, "سهم۲": 0.9, "سهم۳": 0.1})
    liq = pd.Series({"سهم۱": False, "سهم۲": True, "سهم۳": True})

    w = pa.allocate_weights(row, (0.33, 0.34, 0.33), DT, up, dn,
                            pd.DataFrame(), mode="all-in", liq_mask=liq)
    assert w["سهم۱"] == 0.0, "سهم کم معامله نباید وارد رتبه بندی شود"
    assert w["سهم۲"] > 0.9, "برترین سهمِ نقد باید انتخاب شود"

    # در سطح walk-forward هم ماسک اعمال شود
    idx = pd.date_range("2024-06-03 09:00", periods=3, freq="5min")
    up2 = pd.DataFrame(False, index=idx, columns=SYMS)
    dn2 = pd.DataFrame(False, index=idx, columns=SYMS)
    scores = pd.DataFrame({"سهم۱": [1.0] * 3, "سهم۲": [0.5] * 3,
                           "سهم۳": [0.1] * 3}, index=idx)
    liq_df = pd.DataFrame({"سهم۱": [False] * 3, "سهم۲": [True] * 3,
                           "سهم۳": [True] * 3}, index=idx)
    W = pa.allocate_walkforward(scores, None, up2, dn2, pd.DataFrame(),
                                mode="all-in", rebalance_threshold=0.0,
                                liq_mask=liq_df)
    assert (W["سهم۱"] == 0.0).all(), "ماسک نقدشوندگی باید در walkforward اعمال شود"
    assert (W["سهم۲"] > 0.5).all()


# ---------------------------------------------------------------------------
# ۱۵. فاز ۲ — BarrierRanker walk-forward (آموزش causal + رتبه بندی)
# ---------------------------------------------------------------------------
def test_barrier_ranker_walkforward():
    n1, n2 = 2100, 300
    idx1 = pd.date_range("2021-06-01 09:00", periods=n1, freq="5min")
    idx2 = pd.date_range("2024-06-03 09:00", periods=n2, freq="5min")
    idx = idx1.append(idx2)
    n = len(idx)

    # سهم۲: روند صعودی پایدار (سقف بالا را زود می زند)؛ سهم۱: نزولی؛ سهم۳: تصادفی
    rng = np.random.default_rng(11)
    p2 = 100.0 * 1.0025 ** np.arange(n)
    p1 = 100.0 * 0.9975 ** np.arange(n)
    p3 = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.004, n))
    px = pd.DataFrame({"سهم۱": p1, "سهم۲": p2, "سهم۳": p3}, index=idx)

    y = fe.make_triple_barrier_labels(px, ["سهم۱", "سهم۲", "سهم۳"])
    X = pd.DataFrame(index=idx)
    for s in ["سهم۱", "سهم۲", "سهم۳"]:
        X[f"{s}_px"] = px[s]
        X[f"{s}_mom60"] = px[s] / px[s].shift(60) - 1.0

    scores = mt.walkforward_barrier_scores(X, y, ["سهم۱", "سهم۲", "سهم۳"],
                                           test_years=[2024])
    assert len(scores) == n2, "امتیاز باید برای نوبت های ۲۰۲۴ ساخته شود"
    assert scores.notna().all().all(), "امتیاز نباید NaN باشد"
    assert ((scores > 0) & (scores <= 1)).all().all(), "امتیاز = رتبهٔ صدکی در (0,1]"
    # سیگنال کاشته شده باید رتبهٔ سهم۲ را بالا ببرد (walk-forward و causal)
    assert scores["سهم۲"].mean() > scores["سهم۱"].mean(), \
        "سهم صعودی باید احتمال سقف بالاتری داشته باشد"


# ---------------------------------------------------------------------------
# ۱۶. فاز ۲ — بک تست: رژیم نزولی → سبد طلا (به جای نقدِ صرف)
# ---------------------------------------------------------------------------
def test_backtest_bear_regime_holds_gold():
    n = 60
    data = _mk_small_data(n)
    data["macro"]["GOLD"] = np.linspace(100.0, 120.0, n)   # طلا در آزمون +۲۰٪
    idx = data["cal"]
    scores = pd.DataFrame(0.5, index=idx, columns=SYMS)
    rp = pd.DataFrame({"p_bear": 0.90, "p_neutral": 0.08, "p_bull": 0.02},
                      index=idx)

    res = bt.run_backtest(data, scores, rp, years=[2024], mode="auto", top_k=3,
                          rebalance_bars=1, rebalance_threshold=0.0,
                          use_risk=False, freeze_prob=0.0)
    w = res["weights"]
    assert (w["GOLD"] > 0.60).all(), "رژیم نزولی باید سبد را طلا کند"
    assert (w[SYMS].sum(axis=1) < 1e-9).all(), "در رژیم نزولی نباید سهام نگه داشت"
    # طلای صعودی → بازده مثبت (هزینهٔ گپ طلا بسیار کمتر از سهام است)
    assert res["stats"]["cum_pct"] > 0.0, res["stats"]


# ---------------------------------------------------------------------------
# ۱۷. فاز ۲ — اورلی ریسک: سبد ریسک-آف (طلا/دلار) از مقیاس گیری مستثناست
# ---------------------------------------------------------------------------
def test_risk_overlay_exempt_risk_off():
    # vol_target بسیار سخت گیرانه → سهام باید بشدت مقیاس شود
    ro = RiskOverlay5M(stop_loss_pct=0.08, vol_target=0.01, max_dd=0.99)
    w = {"سهم۱": 0.30, "سهم۲": 0.20, "GOLD": 0.40, "USD": 0.05, "CASH": 0.05}
    prices = {"سهم۱": 100.0, "سهم۲": 100.0}
    rets = pd.Series(np.random.default_rng(5).normal(0.0, 0.005, 100))

    wf, info = ro.apply(w, prices, rets, equity_now=100.0)
    assert info["vol_scale"] < 0.5, "vol هدف باید سهام را مقیاس کند"
    assert wf["سهم۱"] < w["سهم۱"] * 0.5, "سهام باید مقیاس شود"
    assert abs(wf["GOLD"] - 0.40) < 1e-12, "طلا نباید به نقد کشیده شود"
    assert abs(wf["USD"] - 0.05) < 1e-12, "دلار نباید به نقد کشیده شود"
    assert abs(sum(wf.values()) - 1.0) < 1e-9
    assert wf["CASH"] > w["CASH"], "کسری سهام باید به نقد برود"


# ---------------------------------------------------------------------------
# ۱۸–۲۰. فاز ۳ — نرمال سازی مقطعی، دمای رژیم، تقویم outer-join
# ---------------------------------------------------------------------------
def test_cs_zscore_normalization():
    idx = pd.date_range("2024-06-01 09:00", periods=10, freq="5min")
    rng = np.random.default_rng(7)
    # بازار مشترک + جزء خاص سهم: میانگین سطری باید صفر شود (حذف نویز macro)
    market = np.linspace(0.0, 1.0, 10)
    W = pd.DataFrame({s: market + rng.normal(0, 0.1, 10) for s in SYMS}, index=idx)
    z = fe.cross_sectional_zscore_block(W)
    assert np.allclose(z.mean(axis=1).to_numpy(), 0.0, atol=1e-12)
    assert np.allclose(z.std(axis=1).to_numpy(), 1.0, atol=1e-9)
    z2 = fe.cross_sectional_zscore_block(W + 5.0)   # شیفت بازار نباید اثر کند
    assert np.allclose(z.to_numpy(), z2.to_numpy(), atol=1e-12)
    # سطر ثابت (انحراف صفر) و سطر تمام خالی → صفر، NaNپراکنده skip می شود
    Wc = W.copy()
    Wc.iloc[0, :] = 3.0
    Wc.iloc[1, :] = np.nan
    Wc.iloc[2, 0] = np.nan
    zc = fe.cross_sectional_zscore_block(Wc)
    assert (zc.iloc[0].abs() < 1e-12).all()
    assert (zc.iloc[1].abs() < 1e-12).all()
    assert np.isfinite(zc.iloc[2]).all()
    # بدون لو-ره: تغییر مقادیر آینده، z نوبت های گذشته را عوض نمی کند
    W3 = W.copy()
    W3.iloc[5:, :] = 999.0
    z3 = fe.cross_sectional_zscore_block(W3)
    assert np.allclose(z.iloc[:5].to_numpy(), z3.iloc[:5].to_numpy(), atol=1e-9)


def test_temperature_scaling():
    pol = np.array([[0.998, 0.001, 0.001], [0.02, 0.10, 0.88]])
    # T=1 هویت است
    assert np.allclose(mt.apply_temperature(pol, 1.0), pol, atol=1e-12)
    soft = mt.apply_temperature(pol, 4.0)
    assert np.allclose(soft.sum(axis=1), 1.0, atol=1e-12)          # جمع هر سطر=۱
    assert soft[0, 0] < pol[0, 0] and soft[0, 1] > pol[0, 1]       # نرم شدگی قطبی
    ent = lambda p: float(-(p * np.log(np.clip(p, 1e-12, 1))).sum(axis=1)[0])
    assert ent(soft) > ent(pol)                                    # آنتروپی بیشتر
    uni = mt.apply_temperature(pol, 1e6)
    assert np.allclose(uni, 1.0 / 3.0, atol=1e-3)                   # T بزرگ → یکنواخت
    # سطح allocator: گذار تدریجی سهام↔طلا.
    # مثال قطبیِ ملایم: خام (sens=0.35) کاملاً ریسک-آف (frac=۰)، نرم شده کسری.
    raw = np.array([[0.70, 0.20, 0.10]])
    assert pa.risk_off_equity_fraction(
        (float(raw[0, 0]), float(raw[0, 1]), float(raw[0, 2])),
        sensitivity=0.35) == 0.0
    q = mt.apply_temperature(raw, 4.0)[0]
    f = pa.risk_off_equity_fraction((float(q[0]), float(q[1]), float(q[2])),
                                    sensitivity=0.35)
    assert 0.0 < f < 1.0, (raw[0], q, f)
    # walkforward wrapper هم دما را اعمال می کند (train در ۲۰۲۳، test در ۲۰۲۴)
    tr_idx = pd.date_range("2023-06-01 09:00", periods=1500, freq="5min")
    te_idx = pd.date_range("2024-06-01 09:00", periods=500, freq="5min")
    idx = tr_idx.append(te_idx)
    gt = np.concatenate([np.linspace(-0.05, 0.05, 1500),
                         np.linspace(-0.05, 0.05, 500)])
    Xf = pd.DataFrame({"gold_ret_5m": np.zeros(len(idx)),
                       "gold_over_tse_ret_60": gt}, index=idx)
    rp1 = mt.walkforward_regime_probs(Xf, test_years=[2024], temperature=1.0)
    rp4 = mt.walkforward_regime_probs(Xf, test_years=[2024], temperature=4.0)
    assert len(rp1) == len(rp4) == 500
    d1 = (rp1["p_bear"] - rp1["p_bull"]).abs().mean()
    d4 = (rp4["p_bear"] - rp4["p_bull"]).abs().mean()
    assert d4 < d1, "دما باید اختلاف قطبی را کاهش دهد"


def _raw_stock_frame(ts, close, symbol):
    return pd.DataFrame({
        "DateTime": list(ts), "Open": close, "High": close, "Low": close,
        "Close": close, "Volume": [1000.0] * len(ts), "TradeCount": [10] * len(ts),
        "is_up_limit": [False] * len(ts), "is_down_limit": [False] * len(ts),
        "symbol": symbol,
    })


def test_calendar_expansion_union():
    base = pd.Timestamp("2024-06-01 09:00")
    t = [base + pd.Timedelta(minutes=5 * i) for i in range(5)]
    A = _raw_stock_frame(t[:3], [100.0, 101.0, 102.0], "A")   # t0..t2
    B = _raw_stock_frame(t[1:4], [200.0, 201.0, 202.0], "B")   # t1..t3
    cal = dp.build_common_calendar({"A": A, "B": B})
    assert list(cal) == t[:4], "اجتماع باید ۴ نوبت باشد (نه تقاطع ۲نوبته)"
    ra = dp.reindex_to_calendar(A, cal)
    assert len(ra) == 4                       # بدون حذف (پیشرو تودرتوی A از ابتدا)
    assert ra["Close"].iloc[-1] == 102.0      # قیمت آخرین معامله ffill شد
    assert ra["Volume"].iloc[-1] == 0.0       # بار بدون معامله → حجم صفر
    assert abs(ra["ret_5m"].iloc[-1]) < 1e-12 # بازده بار خالی = صفر
    assert ra["is_up_limit"].iloc[-1] == False
    rb = dp.reindex_to_calendar(B, cal)
    assert len(rb) == 3                       # نوبت پیش از پذیرش حذف شد
    assert rb["Close"].iloc[0] == 200.0
    assert np.isfinite(rb["ret_5m"]).all()    # بازده بعد از ffill بازمحاسبه شد


# ---------------------------------------------------------------------------
# اجراکننده (قابل اجرا بدون pytest:  python test_trading_5m.py)
# ---------------------------------------------------------------------------
def _main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as e:
            failed.append(name)
            print(f"  FAIL  {name}: {e!r}")
            traceback.print_exc()
    print("-" * 60)
    print(f"  {len(tests) - len(failed)}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
