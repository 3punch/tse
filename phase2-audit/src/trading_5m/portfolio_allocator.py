"""
portfolio_allocator.py — تخصیص سبد ۵-دقیقه‌ای (All-in vs Top-K).
=======================================================================
 ورودی: skor هر سهم از model_training + regime conviction.
 خروجی: وزن‌های دارایی‌ها (۲۰ سهم + طلا + دلار + نقد) برای هر نوبت t.

دو حالت تخصیص:
  ۱. «All-in»: اگر اعتماد به رژیم و sku سهم برتر بالا باشد → ۱۰۰٪ در سهم واحد
     (با احترام به سقف هر دارایی و محدودیت قیمت‌محدود).
  ۲. «Top-K توزیع‌شده»: در غیر این صورت → وزنNERمَی normalization بر اساس skor
     روی K سهم برتر، بقیه به طلا/دلار/نقد.

محدودیت‌ها:
  • Damaneh Nosan: سهم در سقف→خريذ ممنوع؛ در کف→فروش ممنوع.
  • بافر نقد: حداقل CASH_BUFFER همی‌شه حفظ شود.
  • حداکثر وزن هر سهم: MAX_POSITION_PER_STOCK.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config_5m as C

# ---------------------------------------------------------------------------
# کمک‌افزار‌ها
# ---------------------------------------------------------------------------
def _normalize_weights(w: Dict[str, float],
                       cash_buffer: float = C.CASH_BUFFER,
                       max_per_asset: float = C.MAX_POSITION_PER_STOCK) -> Dict[str, float]:
    """نرمال‌سازی وزن‌ها: جمع=۱، غیرمنفی، سقف هر دارایی، بافر نقد."""
    w = {a: max(0.0, float(w.get(a, 0.0))) for a in C.ASSETS_5M}
    w[C.ASSET_CASH] = max(w[C.ASSET_CASH], cash_buffer)

    invest = 1.0 - w[C.ASSET_CASH]
    tradable = [a for a in C.ASSETS_5M if a != C.ASSET_CASH]
    s = sum(w[a] for a in tradable)
    if s <= 0 or invest <= 0:
        return {a: (cash_buffer if a == C.ASSET_CASH else
                    (1.0 - cash_buffer) / max(len(tradable), 1))
                for a in C.ASSETS_5M}
    w = {a: (w[C.ASSET_CASH] if a == C.ASSET_CASH else w[a] / s * invest)
         for a in C.ASSETS_5M}

    # اعمال سقف با مابه‌الت�off trasfer
    for _ in range(10):
        excess = sum(w[a] - max_per_asset for a in tradable if w[a] > max_per_asset)
        if excess <= 1e-12:
            break
        for a in tradable:
            if w[a] > max_per_asset:
                w[a] = max_per_asset
        room = sum(max_per_asset - w[a] for a in tradable if w[a] < max_per_asset)
        if room > 1e-9:
            for a in tradable:
                if w[a] < max_per_asset:
                    w[a] += excess * (max_per_asset - w[a]) / room
        else:
            w[C.ASSET_CASH] = min(1.0, w[C.ASSET_CASH] + excess)

    tot = sum(w.values())
    return {a: w[a] / tot for a in C.ASSETS_5M}

def _apply_price_limit_constraints(w: Dict[str, float],
                                   up_limit: pd.DataFrame,
                                   down_limit: pd.DataFrame,
                                   dt: pd.Timestamp) -> Dict[str, float]:
    """حذف/کاهش وزن سهم‌هایی در قیمت‌محدود (Damaneh Nosan)."""
    out = dict(w)
    for sym in C.STOCK_SYMBOLS:
        if sym not in out:
            continue
        is_ul = False
        is_dl = False
        if dt in up_limit.index and sym in up_limit.columns:
            is_ul = bool(up_limit.loc[dt, sym])
        if dt in down_limit.index and sym in down_limit.columns:
            is_dl = bool(down_limit.loc[dt, sym])
        if is_ul:
            # سقف: نمی‌توان خرید کرد، فقط فروش → وزن را به半 کاهش و بقیه به نقد
            out[sym] = out[sym] * 0.5
            out[C.ASSET_CASH] = out.get(C.ASSET_CASH, 0.0) + out[sym] * 0.5
        elif is_dl:
            # کف: نمی‌توان فروش کرد → وزن حفظ شود (locked)
            pass
    return out

# ---------------------------------------------------------------------------
# فاز ۲ — کمک‌افزار‌های ریسک-آف و انتخاب سهام
# ---------------------------------------------------------------------------
def risk_off_equity_fraction(regime_info: Tuple[float, float, float],
                             sensitivity: float | None = None) -> float:
    """
    سهم «سهام» در سبد = equity_frac ∈ [0,1] (فاز ۲ — تخصیص چند-دارایی):
      equity_frac = 1 − clip((p_bear − p_bull) / sensitivity, 0, 1)

      • رژیم نزولیِ با-اعتماد (p_bear ≫ p_bull) → ۰  → کل ریسک-آف:
        سبد طلا/دلار/نقد به‌جای نقدِ صرف (طلا در ۲۰۲۴–۲۵ +۴۲۴٪ بود).
      • «خنثیِ پر-ریسک» (p_bear > p_bull حتی اگر p_neutral بیشترین باشد)
        → کسری از ریسک-آف به‌صورت پیوسته.
      • رژیم صعودی یا خنثیِ متوازن → ۱ → کل در سهام.

    sensitivity: پارامتر sweep-پذیر (پیش‌فرض C.RISK_OFF_SENSITIVITY).
    """
    p_bear, _p_neutral, p_bull = regime_info
    sens = float(C.RISK_OFF_SENSITIVITY if sensitivity is None else sensitivity)
    sens = max(sens, 1e-6)
    return float(np.clip(1.0 - (p_bear - p_bull) / sens, 0.0, 1.0))


def _select_equity_weights(scores_row: pd.Series,
                           regime_info: Tuple[float, float, float],
                           mode: str,
                           top_k: int,
                           w_prev: Dict[str, float] | None,
                           switch_gap: float) -> Dict[str, float]:
    """
    انتخاب سهم‌های سهامی (بدون نقد/طلا) — خروجی: {سهم: وزن} با جمع ≈ ۱.
    اگر هیچ سهم مثبت/معتبری نباشد → {} (صداکننده کل سهم را به ریسک-آف می‌برد).
    """
    p_bear, p_neutral, p_bull = regime_info
    symbols = list(scores_row.index)
    conv = max(0.0, max(p_bear, p_neutral, p_bull) - 1.0 / 3.0)

    best_sym = scores_row.idxmax()
    best_score = float(scores_row[best_sym])
    _rest = scores_row.drop(labels=[best_sym], errors="ignore")
    second_best = float(_rest.max()) if len(_rest) > 0 else -np.inf
    gap = best_score - second_best

    # --- Switch-Gap (کنترل چرخش): سهم نگه‌داشته‌شده مگر اختلاف > switch_gap ---
    if w_prev:
        _held = [s for s in C.STOCK_SYMBOLS
                 if s in scores_row.index and w_prev.get(s, 0.0) > 0.01]
        if _held:
            cur = max(_held, key=lambda s: float(scores_row[s]))
            if float(scores_row[cur]) >= best_score - switch_gap:
                best_sym = cur
                best_score = float(scores_row[cur])
                _rest = scores_row.drop(labels=[best_sym], errors="ignore")
                second_best = float(_rest.max()) if len(_rest) > 0 else -np.inf
                gap = best_score - second_best

    # All-in اگر: اعتماد به رژیم بالا + اختلاف skor قابل توجه + رژیم نزولی نیست
    force_all_in = (mode == "all-in") or (
        mode == "auto" and
        conv > C.REGIME_CONVICTION_THRESHOLD and
        gap > 0.5 and
        p_bull >= p_bear
    )

    if force_all_in:
        return {best_sym: 1.0}

    # توزیع روی K برتر با softmax
    k = min(top_k, len(symbols))
    top_syms = scores_row.nlargest(k).index.tolist()
    top_scores = scores_row[top_syms]
    pos_mask = top_scores > 0
    if pos_mask.any():
        top_syms = [s for s, m in zip(top_syms, pos_mask) if m]
        top_scores = top_scores[top_scores > 0]
    if len(top_syms) == 0:
        return {}                      # هیچ سهم معتبری نیست → ریسک-آف
    temp = 3.0
    vals = top_scores.values - top_scores.values.max()
    ex = np.exp(temp * vals)
    probs = ex / ex.sum()
    return {s: float(p) for s, p in zip(top_syms, probs)}


# ---------------------------------------------------------------------------
# تابع اصلی تخصیص
# ---------------------------------------------------------------------------
def allocate_weights(scores_row: pd.Series,
                     regime_info: Tuple[float, float, float],
                     dt: pd.Timestamp,
                     up_limit: pd.DataFrame,
                     down_limit: pd.DataFrame,
                     volume: pd.DataFrame,
                     mode: str = "auto",
                     top_k: int = C.TOP_K_DEFAULT,
                     cash_buffer: float = C.CASH_BUFFER,
                     w_prev: Dict[str, float] | None = None,
                     switch_gap: float = C.SWITCH_SCORE_GAP,
                     liq_mask: "pd.Series | None" = None,
                     risk_off_sensitivity: float | None = None) -> Dict[str, float]:
    """
    تخصیص وزن برای نوبت t (فاز ۲: سهام + سبد ریسک-آف چند-دارایی).

    Parameters
    ----------
    scores_row : pd.Series
        skor هر سهم (index=symbols) از model_training.
    regime_info : tuple
        (p_bear, p_neutral, p_bull) از RegimeDetector.
    mode : str
        "all-in" → فقط سهم برتر؛ "top-k" → توزیع روی K برتر؛ "auto" → تصمیم خودکار.
    top_k : int
        تعداد سهم در حالت top-k.
    liq_mask : pd.Series | None
        فاز ۲ — ماسک نقدشوندگی همین نوبت (index=symbols). False = سهم کم‌معامله
        کلاً از رتبه‌بندی حذف می‌شود (before generating rank scores).
    """
    p_bear, p_neutral, p_bull = regime_info
    symbols = list(scores_row.index)

    # --- فاز ۲ — فیلتر نقدشوندگی: سهم کم‌معامله وارد رتبه‌بندی نمی‌شود ---
    if liq_mask is not None and len(liq_mask) > 0:
        mask = liq_mask.reindex(symbols).fillna(False).astype(bool)
        scores_row = scores_row.where(mask, 0.0)

    # --- فاز ۲ — کسری سهام بر اساس رژیم (پیوسته؛ sensitivity قابل sweep) ---
    equity_frac = risk_off_equity_fraction(regime_info,
                                           sensitivity=risk_off_sensitivity)
    investable = 1.0 - cash_buffer

    raw_w = {a: 0.0 for a in C.ASSETS_5M}
    raw_w[C.ASSET_CASH] = cash_buffer

    eq_w: Dict[str, float] = {}
    if equity_frac > 0.0:
        eq_w = _select_equity_weights(scores_row, regime_info, mode=mode,
                                      top_k=top_k, w_prev=w_prev,
                                      switch_gap=switch_gap)
    # اگر سهم معتبری انتخاب نشد → کل سهم سهام نیز به ریسک-آف می‌رود
    eq_used = equity_frac if eq_w else 0.0
    for s, v in eq_w.items():
        raw_w[s] = v * eq_used * investable

    # --- فاز ۲ — سبد ریسک-آف: طلا/دلار/نقد به‌جای نقدِ صرف در رژیم نزولی ---
    ro_budget = investable * (1.0 - eq_used)
    for a, frac in C.RISK_OFF_SPLIT.items():
        if a in raw_w:
            raw_w[a] += ro_budget * float(frac)

    # --- اعمال محدودیت قیمت‌محدود ---
    w_limited = _apply_price_limit_constraints(raw_w, up_limit, down_limit, dt)

    # --- نرمال‌سازی نهایی ---
    w_final = _normalize_weights(w_limited, cash_buffer=cash_buffer,
                                 max_per_asset=C.MAX_POSITION_PER_STOCK)
    return w_final

# ---------------------------------------------------------------------------
# Walker: تخصیص برای همه نوبت‌های آزمون
# ---------------------------------------------------------------------------
def allocate_walkforward(scores: pd.DataFrame,
                         regime_probs: pd.DataFrame | None,
                         up_limit: pd.DataFrame,
                         down_limit: pd.DataFrame,
                         volume: pd.DataFrame,
                         mode: str = "auto",
                         top_k: int = C.TOP_K_DEFAULT,
                         rebalance_threshold: float = C.REBALANCE_THRESHOLD,
                         switch_gap: float = C.SWITCH_SCORE_GAP,
                         liq_mask: "pd.DataFrame | None" = None,
                         risk_off_sensitivity: float | None = None) -> pd.DataFrame:
    """
    تخصیص وزن برای هر نوبت در scores.index.
    فاز ۲: liq_mask (index=time, columns=symbols) → حذف سهم‌های کم‌معامله
    از رتبه‌بندی در همان نوبت.
    بازگشت: DataFrame index=time, columns=assets.
    """
    assets = list(C.ASSETS_5M)
    W = pd.DataFrame(0.0, index=scores.index, columns=assets)

    w_prev_row: Dict[str, float] | None = None
    for dt in scores.index:
        row = scores.loc[dt]
        if regime_probs is not None and dt in regime_probs.index:
            rp = regime_probs.loc[dt]
            regime_info = (float(rp.get("p_bear", 0.33)),
                           float(rp.get("p_neutral", 0.34)),
                           float(rp.get("p_bull", 0.33)))
        else:
            regime_info = (0.33, 0.34, 0.33)

        m = None
        if liq_mask is not None and dt in liq_mask.index:
            m = liq_mask.loc[dt]

        w = allocate_weights(row, regime_info, dt, up_limit, down_limit,
                             volume, mode=mode, top_k=top_k,
                             w_prev=w_prev_row, switch_gap=switch_gap,
                             liq_mask=m,
                             risk_off_sensitivity=risk_off_sensitivity)

        # --- کنترل Turnover: اگر چرخش کمتر از آستانه است، سبد قبلی حفظ شود ---
        if w_prev_row is not None and rebalance_threshold > 0:
            turnover = 0.5 * sum(abs(w.get(a, 0.0) - w_prev_row.get(a, 0.0))
                                 for a in C.ASSETS_5M)
            if turnover < rebalance_threshold:
                w = w_prev_row
        W.loc[dt, assets] = [w.get(a, 0.0) for a in assets]
        w_prev_row = w

    # اطمینان از جمع=۱
    row_sums = W.sum(axis=1)
    W = W.div(row_sums, axis=0)
    return W