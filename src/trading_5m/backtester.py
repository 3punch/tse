"""
backtester.py — موتور بک‌تست ۵-دقیقه‌ای با فرکت واقعی.
======================================================================
 جریان کار:
  ۱. برای هر سال آزمون Y: مدل‌ها فقط روی داده‌های < Y آموزش می‌بینند.
  ۲. در هر نوبت t، وزن مقصد = تخصیص‌دهنده (scores + allocator).
  ۳. اجرا با تأخیر ۱ نوبت (بروز در open نوبت t+1) → جلوگیری از لو-ره.
  ۴. هزینه فقط روی تغییر وزن معین (≥ ۲٪) + جریمهٔ گپ + فریز نقدشوندگی.
  ۵. Damaneh Nosan: سهم در سقف/کف قید معامله می‌شود.
  ۶. خروجی: منحنی equity، وزن‌ها، آمار، مقایسه با خرید-و-نگه‌دار طلا.

حقیقت‌آفرینی: هیچ‌جای به داده آینده دسترسی نیست.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config_5m as C
from risk_5m import RiskOverlay5M

logger = logging.getLogger("trading_5m.backtest")


# ---------------------------------------------------------------------------
# آمار performance
# ---------------------------------------------------------------------------
def perf_stats(eq: pd.Series) -> Dict[str, float]:
    """آمار performance از منحنی equity."""
    r = eq.pct_change().dropna()
    n = len(eq)
    yrs = max(n / (252.0 * 78.0), 1e-9)  # ۵-دقیقه‌ای: ۷۸ نوبت روزانه × ۲۵۲ روز
    cum = float(eq.iloc[-1] / eq.iloc[0] - 1) * 100
    ann = (float(eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100
    dd = float(((eq.cummax() - eq) / eq.cummax()).max()) * 100
    sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(252 * 78)) if len(r) > 5 else 0.0
    dn = r[r < 0].std()
    so = float(r.mean() / (dn + 1e-12) * np.sqrt(252 * 78)) if len(r) > 5 else 0.0
    win = float((r > 0).mean() * 100)
    calmar = ann / dd if dd > 1e-9 else 0.0
    return {"cum_pct": round(cum, 2), "ann_pct": round(ann, 2),
            "maxdd_pct": round(dd, 2), "sharpe": round(sh, 3),
            "sortino": round(so, 3), "calmar": round(calmar, 3),
            "win_rate_pct": round(win, 1)}

def _turnover_cost(w_prev: Dict[str, float], w_new: Dict[str, float],
                   assets: List[str], cost_multiplier: float = 1.0) -> float:
    """هزینه گردش فقط روی تغییر وزن معین (≥ ۲٪)."""
    cost = 0.0
    for a in assets:
        ch = abs(w_new.get(a, 0.0) - w_prev.get(a, 0.0))
        if ch > 0.02:
            asset_key = "STOCK" if a not in (C.ASSET_GOLD, C.ASSET_USD, C.ASSET_CASH) else a
            cost += ch * cost_multiplier * (C.FEES_PER_SIDE.get(asset_key, 0.00438) +
                                            C.SLIPPAGE_PER_SIDE.get(asset_key, 0.0030))
    return cost


def _gap_penalty(w: Dict[str, float], assets: List[str],
                 cost_multiplier: float = 1.0) -> float:
    """جرمهٔ gap شبانه/نوبت‌به‌نوبت روی دارایی‌های غیرنقد."""
    pen = 0.0
    for a in assets:
        if a == C.ASSET_CASH:
            continue
        asset_key = "STOCK" if a not in (C.ASSET_GOLD, C.ASSET_USD, C.ASSET_CASH) else a
        pen += w.get(a, 0.0) * cost_multiplier * C.GAP_PENALTY.get(asset_key, 0.002)
    return pen

# ---------------------------------------------------------------------------
# بک‌تست اصلی
# ---------------------------------------------------------------------------
def run_backtest(data: Dict[str, object],
                 scores: pd.DataFrame,
                 regime_probs: pd.DataFrame | None,
                 years: List[int] = None,
                 mode: str = "auto",
                 top_k: int = C.TOP_K_DEFAULT,
                 rebalance_bars: int = C.REBALANCE_BARS,
                 use_risk: bool = True,
                 rebalance_threshold: float = C.REBALANCE_THRESHOLD,
                 switch_gap: float = C.SWITCH_SCORE_GAP,
                 execution_delay_bars: int = C.EXECUTION_DELAY_BARS,
                 cost_multiplier: float = C.COST_MULTIPLIER,
                 freeze_prob: float = C.FREEZE_PROB,
                 freeze_extra_delay_bars: int = C.FREEZE_EXTRA_DELAY_BARS,
                 risk_off_sensitivity: float | None = None) -> Dict[str, object]:
    """
    بک‌تست walk-forward ۵-دقیقه‌ای.

    Parameters
    ----------
    data : خروجی data_preprocessing.load_all()
    scores : DataFrame skor هر سهم (index=time, columns=symbols)
    regime_probs : DataFrame احتمالات رژیم (اختیاری)
    years : سال‌های آزمون
    mode : "all-in" / "top-k" / "auto"
    """
    from portfolio_allocator import allocate_walkforward

    years = years or C.YEARS
    px = data["px"]
    ret = data["ret"]
    up_limit = data["up_limit"]
    down_limit = data["down_limit"]
    volume = data["volume"]
    macro = data["macro"]
    cal = data["cal"]

    symbols = C.STOCK_SYMBOLS if C.STOCK_SYMBOLS else list(px.columns)
    assets = list(C.ASSETS_5M) if C.ASSETS_5M else symbols + [C.ASSET_GOLD, C.ASSET_USD, C.ASSET_CASH]

    # workload indices per year
    test_idx = cal[cal.year.isin(years)]
    if len(test_idx) == 0:
        raise ValueError("هیچ نوبت آزمونی برای سال‌های مشخص نشده است")

    # warm-up equity/peak از قبل از test (causal)
    warm_idx = cal[cal < test_idx[0]]
    warmup_eq = 1.0
    peak = 1.0
    if len(warm_idx) > 0:
        warm_ret = ret.reindex(warm_idx)[symbols].mean(axis=1).fillna(0.0)
        for r in warm_ret:
            warmup_eq *= (1.0 + r)
            peak = max(peak, warmup_eq)

    # فاز ۲ — ماسک نقدشوندگی: ارزش معاملات ۴ جلسه‌ای ≥ چارک LIQUIDITY_PCTL
    # بین-سهمی همان نوبت (رویکرد صدکی = مقاوم در برابر تورم ایران).
    liq_mask = None
    try:
        val = (px[symbols] * volume[symbols]).rolling(
            C.LIQUIDITY_LOOKBACK_BARS, min_periods=1).sum()
        floor = val.quantile(C.LIQUIDITY_PCTL, axis=1)
        liq_mask = val.ge(floor, axis=0) & (val > 0)
        if C.MIN_LIQUIDITY_VALUE_IRR > 0:
            liq_mask = liq_mask & (val > C.MIN_LIQUIDITY_VALUE_IRR)
    except Exception as exc:  # pragma: no cover
        logger.warning("ماسک نقدشوندگی ساخته نشد: %s", exc)
        liq_mask = None

    # تخصیص وزن‌ها (walk-forward)
    W = allocate_walkforward(scores, regime_probs, up_limit, down_limit,
                             volume, mode=mode, top_k=top_k,
                             rebalance_threshold=rebalance_threshold,
                             switch_gap=switch_gap, liq_mask=liq_mask,
                             risk_off_sensitivity=risk_off_sensitivity)
    W = W.reindex(test_idx).ffill().fillna(1.0 / len(assets))

    # شبیه‌سازی روزبه‌روز (نوبت به نوبت)
    rng = np.random.default_rng(C.RANDOM_SEED)
    eq = [1.0]
    eq_idx = [test_idx[0]]
    # w_held = وزن‌های واقعاً نگه‌داشته‌شده (بین rebalance ها تغییر نمی‌کند)
    w_held = W.loc[test_idx[0]].to_dict() if test_idx[0] in W.index else {a: 1.0 / len(assets) for a in assets}
    total_cost = 0.0
    n_rebalances = 0
    n_stop_events = 0
    weight_rows = []
    port_rets = []
    risk_rows = []
    running_eq = warmup_eq
    running_peak = peak

    # لایهٔ ریسک (فقط اگر use_risk) — همهٔ ورودی‌ها trailing/causal هستند
    overlay = RiskOverlay5M(stop_loss_pct=C.STOP_LOSS_PCT,
                            vol_target=C.VOL_TARGET,
                            vol_window=C.RISK_VOL_WINDOW) if use_risk else None

    # trova rebalance events (فقط هر rebalance_bars نوبت)
    rebal_mask = np.zeros(len(test_idx), dtype=bool)
    rebal_mask[::rebalance_bars] = True

    # Pre-compute macro 5-min returns for gold/USD
    macro_ret = macro.pct_change()

    for i, dt in enumerate(test_idx):
        # Determine execution: delay means signal at dt executes at dt+delay
        exec_idx = i + execution_delay_bars
        if exec_idx >= len(test_idx):
            break
        exec_dt = test_idx[exec_idx]

        # الوزن مقصد از نوبت dt (signal time)
        w_target = W.loc[dt].to_dict() if dt in W.index else {a: 1.0/len(assets) for a in assets}

        # --- لایهٔ ریسک: فقط اطلاعات تا t (قیمت جاری، بازده‌های اخیر، equity) ---
        risk_triggered = False
        if overlay is not None:
            px_row = px.loc[dt] if dt in px.index else None
            prices_now = {}
            if px_row is not None:
                for s in symbols:
                    if s in px_row.index:
                        v = px_row[s]
                        if pd.notna(v) and float(v) > 0:
                            prices_now[s] = float(v)
            w_target, rinfo = overlay.apply(
                w_target, prices_now,
                pd.Series(port_rets[-C.RISK_VOL_WINDOW:]),
                equity_now=eq[-1])
            risk_rows.append({
                "date": dt, "dd_guard_active": rinfo["dd_guard_active"],
                "dd_scale": rinfo["dd_scale"], "vol_scale": rinfo["vol_scale"],
                "combined_scale": rinfo["combined_scale"],
                "stop_loss_hit": ",".join(rinfo["stop_loss_hit"])})
            if rinfo["stop_loss_hit"]:
                # خروج اضطراری فقط وقتی سهم واقعاً هنوز در سبد است؛
                # تکرارِ همان استاپ در نوبت‌های بعد (وقتی وزن از قبل صفر شده)
                # نباید rebalance اجباری (و gap-penalty) ایجاد کند.
                _exited = [s for s in rinfo["stop_loss_hit"]
                           if w_held.get(s, 0.0) > 0.0]
                if _exited:
                    risk_triggered = True
                    n_stop_events += len(_exited)

        # 재balancing فقط در نوبت‌های rebalance (یا تریگر استاپ)
        is_rebal = rebal_mask[i] or risk_triggered

        # هزینه گردش فقط هنگام 재balancing (فقط روی تغییر معین)
        if is_rebal:
            # freeze simulation
            frozen = freeze_prob > 0 and rng.random() < freeze_prob
            eff_delay = execution_delay_bars + (freeze_extra_delay_bars if frozen else 0)
            day_cost = _turnover_cost(w_held, w_target, assets, cost_multiplier)
            gap = _gap_penalty(w_target, assets, cost_multiplier)
            total_cost += day_cost + gap
            w_held = dict(w_target)
            n_rebalances += 1
        else:
            day_cost = 0.0
            gap = 0.0

        # بازده نوبت اجرا (exec_dt) — شامل سهام + طلا + دلار
        r_day = ret.loc[exec_dt]
        macro_r = macro_ret.loc[exec_dt] if exec_dt in macro_ret.index else pd.Series()
        gross = 0.0
        for a in assets:
            if a == C.ASSET_CASH:
                continue
            # بازده با وزن‌های نگه‌داشته‌شده (بین rebalance ها وزن ثابت می‌ماند)
            wa = w_held.get(a, 0.0)
            if wa == 0.0:
                continue
            if a in r_day.index:
                gross += wa * float(r_day.get(a, 0.0))
            elif a in macro_r.index:
                gross += wa * float(macro_r.get(a, 0.0))
            # macro assets without intraday data → ~0 return (daily ffill already applied)

        new_eq = eq[-1] * (1.0 + gross - day_cost - gap)
        port_rets.append((new_eq / eq[-1]) - 1.0)
        eq.append(new_eq)
        eq_idx.append(exec_dt)
        running_eq = new_eq
        running_peak = max(running_peak, new_eq)
        weight_rows.append({"date": exec_dt, **w_held})

    equity = pd.Series(eq[1:], index=pd.DatetimeIndex(eq_idx[1:]))
    equity = equity[~equity.index.duplicated(keep="first")].sort_index()
    weights_df = pd.DataFrame(weight_rows)
    if not weights_df.empty:
        weights_df = weights_df.set_index("date")

    stats = perf_stats(equity)
    stats.update({"total_cost_pct": round(total_cost * 100, 2),
                  "n_bars": int(len(eq_idx) - 1),
                  "n_rebalances": n_rebalances,
                  "n_stop_events": n_stop_events,
                  "use_risk": bool(use_risk),
                  "mode": mode})

    risk_df = pd.DataFrame(risk_rows)
    if not risk_df.empty:
        risk_df = risk_df.set_index("date")

    # buy-and-hold benchmarks (stocks + gold + USD)
    bh = {}
    for a in symbols + [C.ASSET_GOLD, C.ASSET_USD]:
        if a in px.columns:
            s = px[a].reindex(test_idx).ffill()
        elif a in macro.columns:
            s = macro[a].reindex(test_idx).ffill()
        else:
            continue
        s = s[s > 0]
        if len(s) > 2:
            bh[a] = perf_stats(s)

    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh, "risk": risk_df, "years": years}