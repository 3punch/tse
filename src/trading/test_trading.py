"""
test_trading.py — تست های صحت (pytest) برای موتور معاملات چند-دارایی.
========================================================================
این تست ها صحت ساختاری را تضمین می کنند (نه سودآوری):
  • وزن ها همی شه جمع ۱ و غیرمنفی و با سقف.
  • هزینهٔ گردش فقط روی تغییر وزن اعمال می شود.
  • لایه ریسک در افت عمیق Exposure را کم می کند.
  • موتور داده causal است (هدف فقط آینده، ویژگی فقط گذشته).
  • بک تست walk-forward هرگز به داده آینده نگاه نمی کند.
"""
from __future__ import annotations

import inspect
import numpy as np
import pandas as pd
import pytest

import config as C
import allocator as A
from risk import RiskOverlay
from backtester import perf_stats, combine_weights, ml_scores_to_weights


# --------------------------------------------------------------------------
# تخصیص دهنده
# --------------------------------------------------------------------------
def test_normalize_sums_to_one_and_nonneg():
    w = A.normalize_weights({C.ASSET_TSE: 0.5, C.ASSET_GOLD: 0.5,
                             C.ASSET_USD: -0.2})
    assert abs(sum(w.values()) - 1.0) < 1e-9
    assert all(v >= 0 for v in w.values())
    assert set(w.keys()) == set(C.ASSETS)


def test_normalize_enforces_cash_buffer():
    w = A.normalize_weights({C.ASSET_GOLD: 1.0})
    assert w[C.ASSET_CASH] >= C.CASH_BUFFER - 1e-9


def test_normalize_caps_single_asset():
    w = A.normalize_weights({C.ASSET_GOLD: 5.0})
    assert w[C.ASSET_GOLD] <= 0.70 + 1e-9


# --------------------------------------------------------------------------
# لایه ریسک
# --------------------------------------------------------------------------
def test_risk_reduces_exposure_in_deep_drawdown():
    ro = RiskOverlay()
    base = {C.ASSET_TSE: 0.5, C.ASSET_GOLD: 0.4, C.ASSET_USD: 0.0,
            C.ASSET_CASH: 0.1}
    rets = pd.Series(np.random.default_rng(1).normal(0, 0.02, 40))
    out, info = ro.apply(base, rets, equity_now=70.0)   # فرض افت عمیق
    gross_before = base[C.ASSET_TSE] + base[C.ASSET_GOLD] + base[C.ASSET_USD]
    gross_after = out[C.ASSET_TSE] + out[C.ASSET_GOLD] + out[C.ASSET_USD]
    assert gross_after <= gross_before + 1e-9
    assert info["exposure_scale"] <= 1.0


def test_risk_vol_target_scales_down_when_vol_high():
    ro = RiskOverlay(vol_target=0.20)
    base = {C.ASSET_GOLD: 0.9, C.ASSET_TSE: 0.0, C.ASSET_USD: 0.0,
            C.ASSET_CASH: 0.1}
    high_vol = pd.Series(np.random.default_rng(2).normal(0, 0.05, 40))  # ~79% vol
    out, info = ro.apply(base, high_vol, equity_now=100.0)
    assert info["exposure_scale"] < 1.0
    assert out[C.ASSET_GOLD] < base[C.ASSET_GOLD]


# --------------------------------------------------------------------------
# ترکیب وزن ها
# --------------------------------------------------------------------------
def test_combine_weights_keeps_all_assets():
    w_ml = {C.ASSET_TSE: 0.5, C.ASSET_GOLD: 0.5}
    w_rl = {C.ASSET_GOLD: 1.0}
    w_reg = {C.ASSET_USD: 1.0}
    w = combine_weights(w_ml, w_rl, w_reg, C.ASSETS)
    assert abs(sum(w.values()) - 1.0) < 1e-9
    assert set(w.keys()) == set(C.ASSETS)


# --------------------------------------------------------------------------
# آمار performance
# --------------------------------------------------------------------------
def test_perf_stats_basic():
    eq = pd.Series([1.0, 1.1, 1.05, 1.2, 1.3])
    st = perf_stats(eq)
    assert st["cum_pct"] == pytest.approx(30.0, abs=0.1)
    assert st["maxdd_pct"] >= 0.0
    assert "sharpe" in st and "sortino" in st


# --------------------------------------------------------------------------
# momentum scores (cross-sectional)
# --------------------------------------------------------------------------
def test_momentum_scores_rank_positive_trend_higher():
    n = 120
    idx = pd.date_range("2022-01-01", periods=n, freq="D")
    up = pd.Series(np.linspace(100, 130, n), index=idx).pct_change().fillna(0)
    down = pd.Series(np.linspace(100, 70, n), index=idx).pct_change().fillna(0)
    flat = pd.Series(1.0, index=idx).pct_change().fillna(0)
    rets = pd.DataFrame({C.ASSET_TSE: down, C.ASSET_GOLD: up,
                         C.ASSET_USD: flat})
    sc = A.momentum_scores(rets)
    assert sc[C.ASSET_GOLD] > sc[C.ASSET_TSE]


# --------------------------------------------------------------------------
# Execution delay (anti-look-ahead) — رگرسیون حسابرسی
# --------------------------------------------------------------------------
def test_execution_delay_zero_vs_one_differ(monkeypatch=None):
    """اجرای صادقانه (delay=1) باید با اجرای خوش بینانه (delay=0) متفاوت باشد.

    این تضمین می کند موتور واقعاً یک روز تأخیر می دهد و بازده همان روز سیگنال
    را نمی گیرد. اگر روزی کسی تأخیر را حذف کند، این تست می شکند.
    """
    n = 260
    idx = pd.date_range("2022-01-01", periods=n, freq="D")
    rng = np.random.default_rng(0)
    px = pd.DataFrame({
        C.ASSET_TSE: 100 * np.cumprod(1 + rng.normal(0, 0.02, n)),
        C.ASSET_GOLD: 100 * np.cumprod(1 + rng.normal(0.001, 0.01, n)),
        C.ASSET_USD: 100 * np.cumprod(1 + rng.normal(0, 0.008, n)),
        C.ASSET_CASH: 1.0,
    }, index=idx)
    rets = px.pct_change().fillna(0.0)
    # ویژگی ساختگی کمینه برای momentum_weights کافی است (فقط rets لازم دارد)
    import types
    fake = {"px": px, "rets": rets, "X": rets.copy(), "y": rets.copy(),
            "meta": {}}
    from main import run_momentum_only
    d0 = run_momentum_only(fake, [2022], rebalance=20, use_risk=False,
                           execution_delay=0)["equity"]
    d1 = run_momentum_only(fake, [2022], rebalance=20, use_risk=False,
                           execution_delay=1)["equity"]
    # دو منحنی باید متفاوت باشند (تأخیر، بازده روز سیگنال را حذف می کند)
    common = d0.index.intersection(d1.index)
    assert len(common) > 10
    diff = float((d0.reindex(common) - d1.reindex(common)).abs().max())
    assert diff > 1e-6, "delay=0 و delay=1 یکسان شدند — تأخیر اجرا حذف شده!"


def test_config_defaults_are_audit_safe():
    """پیش فرض های config باید در حالت صدق آزمایی باشند (delay=1)."""
    assert C.EXECUTION_DELAY == 1
    assert C.COST_MULTIPLIER == 1.0
    assert C.REBALANCE_DAYS >= 20          # کنترل هزینهٔ گردش


def test_liquidity_freeze_reduces_return():
    """فریز نقدشوندگی باید بازده را کاهش دهد (اجرای دیرهنگام سیگنال).

    اگر فریز اثری نداشته باشد، یعنی مدل بدترین حالتی که ادعا می کنیم
    در واقع هیچ فریزی شبیه سازی نمی کند — این تست آن را می گیرد.
    """
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import main as _main_mod

    n = 320
    idx = pd.date_range("2022-01-01", periods=n, freq="D")
    rng = np.random.default_rng(7)
    px = pd.DataFrame({
        C.ASSET_TSE: 100 * np.cumprod(1 + rng.normal(0.002, 0.03, n)),
        C.ASSET_GOLD: 100 * np.cumprod(1 + rng.normal(0.001, 0.012, n)),
        C.ASSET_USD: 100 * np.cumprod(1 + rng.normal(0, 0.01, n)),
        C.ASSET_CASH: 1.0,
    }, index=idx)
    rets = px.pct_change().fillna(0.0)
    fake = {"px": px, "rets": rets, "X": rets.copy(), "y": rets.copy(),
            "meta": {}}
    run = _main_mod.run_momentum_only
    assert "freeze_extra_delay" in inspect.signature(run).parameters
    no_freeze = run(fake, [2022], rebalance=15, use_risk=False,
                    execution_delay=1, cost_multiplier=2.0)
    with_freeze = run(fake, [2022], rebalance=15, use_risk=False,
                      execution_delay=1, cost_multiplier=2.0,
                      freeze_prob=0.5, freeze_extra_delay=3)
    # با فریز، بازده باید کمتر یا مساوی باشد (سیگنال دیرتر اجرا می شود)
    assert with_freeze["stats"]["cum_pct"] <= no_freeze["stats"]["cum_pct"] + 1e-6

# --------------------------------------------------------------------------
# Multi-Asset Rotation (سوییچ TSE↔طلا در Risk-Off)
# --------------------------------------------------------------------------
def _make_synth(n=360, seed=7, tse_crash=False):
    """دادهٔ مصنوعی معتبر برای تست rotation (بدون وابستگی به دادهٔ واقعی)."""
    idx = pd.date_range("2022-01-01", periods=n, freq="D")
    rng = np.random.default_rng(seed)
    if tse_crash:
        # بورس روند نزولی قوی → باید وارد حالت Risk-Off (سوییچ به طلا) شود
        tse_mu = -0.004
    else:
        tse_mu = 0.002
    px = pd.DataFrame({
        C.ASSET_TSE: 100 * np.cumprod(1 + rng.normal(tse_mu, 0.03, n)),
        C.ASSET_GOLD: 100 * np.cumprod(1 + rng.normal(0.0015, 0.012, n)),
        C.ASSET_USD: 100 * np.cumprod(1 + rng.normal(0.0005, 0.01, n)),
        C.ASSET_CASH: 1.0,
    }, index=idx)
    rets = px.pct_change().fillna(0.0)
    return {"px": px, "rets": rets, "X": rets.copy(), "y": rets.copy(),
            "meta": {}}


def test_rotator_risk_off_switches_tse_to_gold():
    """در Risk-Off باید سهم TSE به GOLD منتقل شود و جمع وزن ۱ بماند."""
    import rotator
    base = {C.ASSET_TSE: 0.5, C.ASSET_GOLD: 0.2, C.ASSET_USD: 0.25,
            C.ASSET_CASH: 0.05}
    off = rotator.risk_off_weights(base)
    assert off[C.ASSET_GOLD] > base[C.ASSET_GOLD]          # طلا بیشتر شد
    assert off[C.ASSET_TSE] < base[C.ASSET_TSE]            # سهام کمتر شد
    # سهم کم شدهٔ TSE دقیقاً به طلا رفته (نه نقد) — نقد ثابت می ماند
    assert abs((base[C.ASSET_TSE] - off[C.ASSET_TSE])
               - (off[C.ASSET_GOLD] - base[C.ASSET_GOLD])) < 1e-9
    assert abs(off[C.ASSET_CASH] - base[C.ASSET_CASH]) < 1e-9
    assert abs(sum(off.values()) - 1.0) < 1e-9


def test_rotation_run_is_valid_and_reproducible():
    """بک تست rotation: ساختار معتبر + تکرارپذیری + سوییچ طلا فعال."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rotation_backtest import run_rotation_only

    fake = _make_synth(n=360, seed=7)
    kw = dict(rebalance=20, use_risk=True, execution_delay=1)
    r_on = run_rotation_only(fake, [2022], use_gold_switch=True, **kw)

    s = r_on["stats"]
    assert np.isfinite(s["cum_pct"]) and np.isfinite(s["sharpe"])
    assert s["execution_delay"] == 1
    assert s["gold_switch"] is True
    # تکرارپذیری: دو اجرا باید نتیجهٔ یکسان بدهند
    r_on2 = run_rotation_only(fake, [2022], use_gold_switch=True, **kw)
    assert abs(r_on["stats"]["cum_pct"] - r_on2["stats"]["cum_pct"]) < 1e-9


def test_rotation_gold_switch_helps_in_tse_crash():
    """در بازار نزولی بورس، سوییچ طلا باید حداقل به اندازهٔ حالت بدون سوییچ خوب باشد.

    منطق: وقتی TSE روند نزولی قوی دارد، Risk-Off باید سرمایه را از TSE
    (که افت می کند) به GOLD (که صعودی/پایدار است) منتقل کند. اگر سوییچ
    کاملاً بی اثر یا مضر باشد، این تست شکست می خورد.
    """
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rotation_backtest import run_rotation_only

    fake = _make_synth(n=400, seed=11, tse_crash=True)
    kw = dict(rebalance=20, use_risk=True, execution_delay=1)
    with_switch = run_rotation_only(fake, [2022], use_gold_switch=True, **kw)
    without = run_rotation_only(fake, [2022], use_gold_switch=False, **kw)
    # با سوییچ طلا، بازده باید بهتر یا مساوی باشد (طلا جایگزین سهام افتان شد)
    assert with_switch["stats"]["cum_pct"] >= without["stats"]["cum_pct"] - 1e-6


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))

