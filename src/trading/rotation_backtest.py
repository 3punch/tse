"""
rotation_backtest.py — بک‌تست Multi-Asset Rotation (سوییچ سهام↔طلا در Risk-Off).
==============================================================================
جدا از main.run_momentum_only تا تغییرات rotation بدون دست‌زدن به کد پایه
قابل نگهداری باشد. منطق اجرا (تأخیر T+1، هزینه روی تغییر وزن هدف، gap،
فریز نقدشوندگی) عمداً همان‌قدر محافظه‌کار است که در audit تأیید شد.

تفاوت کلیدی با run_momentum_only:
  • لایهٔ rotator: سیگنال MA200 + Drawdown-Guard (+ML اختیاری) تصمیم
    Risk-On/Off می‌گیرد. در Risk-Off «نقد/نیمه‌سهام» به **طلا** منتقل می‌شود
    نه اینکه سرمایه بی‌بازده بنشیند.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

import config as C
import rotator
from allocator import momentum_weights, normalize_weights
from backtester import perf_stats

logger = logging.getLogger("trading.rotation")


def run_rotation_only(data: dict, years: list,
                      rebalance: int = C.REBALANCE_DAYS,
                      use_risk: bool = True,
                      use_gold_switch: bool = True,
                      use_ml: bool = False,
                      ma_window: int = 200,
                      execution_delay: int = C.EXECUTION_DELAY,
                      cost_multiplier: float = C.COST_MULTIPLIER,
                      freeze_prob: float = 0.0,
                      freeze_extra_delay: int = 0) -> dict:
    """بک‌تست Multi-Asset Rotation — سوییچ سهام↔طلا در Risk-Off.

    جریان:
      1. base_weights = تخصیص momentum (سهام/طلا/دلار) هر rebalance.
      2. لایه rotation (causal): MA200 + Drawdown-Guard (+ML اختیاری) →
         Risk-Off ⇒ نقد/نیمه‌سهام به طلا منتقل می‌شود (به‌جای نقد ماندن).
      3. لایه risk (vol-target + dd-guard) روی وزن نهایی.
      4. اجرا با تأخیر open T+1 + هزینه + فریز نقدشوندگی.

    use_ml=True امتیاز‌های ML را هم می‌گیرد (کندتر). پیش‌فرض False = سریع،
    مبتنی بر MA200 + momentum.
    """
    from risk import RiskOverlay
    px, rets = data["px"], data["rets"]
    assets = [a for a in C.ASSETS if a in px.columns]
    test_idx = px.index[px.index.year.isin(years)]
    rng = np.random.default_rng(C.RANDOM_SEED)

    # ---- امتیاز‌های ML (اختیاری، walk-forward) ----
    ml_scores = None
    if use_ml:
        from ml_models import walkforward_scores
        logger.info("walk-forward ML scoring for rotation (years=%s)", years)
        ml_scores = walkforward_scores(data["X"], data["y"], years)

    # ---- warm-up equity/peak برای DD-guard معتبر (causal، پیش از test) ----
    peak = -np.inf
    warmup_eq = 1.0
    warm = px.index[px.index < test_idx[0]]
    for r in rets.loc[warm, C.ASSET_TSE].tail(250):
        warmup_eq *= (1.0 + r)
        peak = max(peak, warmup_eq)
    peak = max(peak, 1.0)
    running_eq = warmup_eq

    # ---- مرحلهٔ ۱: base momentum + rotation → وزن هدف causal هر روز ----
    target_w = {}
    cur_base = {a: 1.0 / len(assets) for a in assets}
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        if i % rebalance == 0 or (i > 0 and dt.year != test_idx[i - 1].year):
            cur_base = momentum_weights(hist) if len(hist) > 60 else \
                normalize_weights({a: 1.0 / len(assets) for a in assets})
        w_target = rotator.rotation_weights(
            px[C.ASSET_TSE], hist, cur_base, equity_now=running_eq,
            peak=peak, ml_scores=ml_scores, dt=dt, ma_window=ma_window,
            require_gold_switch=use_gold_switch)
        target_w[dt] = dict(w_target)
        r_day = rets.loc[dt]
        day_gross = sum(w_target[a] * (0.0 if a == C.ASSET_CASH
                        else r_day.get(a, 0.0)) for a in assets)
        running_eq *= (1.0 + day_gross)
        peak = max(peak, running_eq)

    # ---- تعیین تأخیر اجرای هر بازتنظیم با فریز احتمالی ----
    rebal_events = []
    for i, dt in enumerate(test_idx):
        is_rebal = (i % rebalance == 0 or
                    (i > 0 and dt.year != test_idx[i - 1].year))
        if is_rebal:
            frozen = freeze_prob > 0 and rng.random() < freeze_prob
            eff = execution_delay + (freeze_extra_delay if frozen else 0)
            j = i + eff
            if j < len(test_idx):
                rebal_events.append((j, dt))
    exec_map = {j: dt for j, dt in rebal_events}

    # ---- مرحلهٔ ۲: اجرا با تأخیر + هزینه روی روز اجرا ----
    risk = RiskOverlay() if use_risk else None
    eq = [1.0]
    eq_idx = [test_idx[0]]
    w_prev_raw = None
    total_cost = 0.0
    port_rets = []
    weight_rows = []
    active_sig = test_idx[0]
    for k in range(execution_delay, len(test_idx)):
        exec_dt = test_idx[k]
        if k in exec_map:
            active_sig = exec_map[k]
        sig_dt = active_sig
        w_raw = dict(target_w[sig_dt])
        w = dict(w_raw)
        if risk is not None:
            pr = pd.Series(port_rets[-25:])
            w, _ = risk.apply(w, pr, equity_now=eq[-1])
        if w_prev_raw is None:
            change = {a: w_raw[a] for a in assets}
        else:
            change = {a: abs(w_raw[a] - w_prev_raw[a]) for a in assets}
        traded = sum(change.values()) > 0.02
        day_cost = sum((c if c > 0.02 else 0.0) * cost_multiplier *
                       (C.FEES_PER_SIDE[a] + C.SLIPPAGE_PER_SIDE[a])
                       for a, c in change.items())
        gap = (sum(w[a] * cost_multiplier * C.GAP_PENALTY[a]
                   for a in assets if a != C.ASSET_CASH)
               if traded else 0.0)
        total_cost += day_cost + gap
        r_day = rets.loc[exec_dt]
        gross = sum(w[a] * (0.0 if a == C.ASSET_CASH else r_day.get(a, 0.0))
                    for a in assets)
        new_eq = eq[-1] * (1.0 + gross - day_cost - gap)
        port_rets.append((new_eq / eq[-1]) - 1.0)
        eq.append(new_eq)
        eq_idx.append(exec_dt)
        w_prev_raw = w_raw
        weight_rows.append({"date": exec_dt, **w})

    equity = pd.Series([1.0] + eq[1:], index=pd.DatetimeIndex(eq_idx))
    equity = equity[~equity.index.duplicated(keep="first")].sort_index()
    weights_df = pd.DataFrame(weight_rows)
    if not weights_df.empty:
        weights_df = weights_df.set_index("date")
    stats = perf_stats(equity)
    stats.update({"total_cost_pct": round(total_cost * 100, 2),
                  "n_days": int(len(eq_idx) - 1), "use_rl": False,
                  "execution_delay": execution_delay,
                  "cost_multiplier": cost_multiplier,
                  "use_ml": use_ml, "ma_window": ma_window,
                  "gold_switch": use_gold_switch})
    bh_curves, bh = {}, {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a].reindex(test_idx).ffill()
        bh_curves[a] = pd.Series((s / s.iloc[0]).values, index=test_idx)
        bh[a] = perf_stats(bh_curves[a])
    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh, "bh_curves": bh_curves}

