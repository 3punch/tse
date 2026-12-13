"""
rotator.py — منطق Multi-Asset Rotation (سوییچ سهام ↔ طلا) با MA200 و Risk-Off.
==============================================================================
هدف: در دوره های رکود/ریزش بورس، سرمایه به جای نقد ماندن (سود ۰٪) وارد
صندوق طلا شود.

سیگنال های ورود/خروج (همه causal — فقط از داده تا close روز T):
  1. **MA200 (رژیم بورس):** اگر شاخص کل (سبد هم وزن TSE) بالای میانگین ۲۰۰
     روزه باشد → Risk-On؛ زیر آن → Risk-Off.
  2. **ML signal (اختیاری):** امتیاز ensemble برای سبد سهام در برابر مومنتوم
     طلا. اگر ML سهام را قوی تر از طلا ببیند → Risk-On؛ در غیر این صورت
     (یا وقتی ML خنثی است) → وزن به MA200 داده می شود.
  3. **Drawdown Guard:** اگر افت تجمعی سبد از اوج از آستانه گذشت → Risk-Off.

رفتار:
  • **Risk-On:** سرمایه طبق تخصیص momentum بین سهام/طلا/دلار (فرمول قبلی).
  • **Risk-Off:** به جای نقد، وزن اصلیِ سبد به **طلا** منتقل می شود
    (۰ یا کم حجم نقد). طلا در بازار ایران روند صعودی بلندمدت دارد، پس
    «پناهگاه سودآور» به جای «نقد بی بازده».
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

import config as C

# پارامتر های پیش فرض سوئیچ Risk-Off (برای grid-search/audit قابل تغییر)
RISK_OFF_SWITCH = 1.0   # کسرِ سهم TSE که در Risk-Off به طلا می رود


def tse_ma200_signal(px: pd.Series, dt: pd.Timestamp,
                     ma_window: int = 200) -> Optional[bool]:
    """سیگنال رژیم بر اساس MA200 — causal (فقط داده ≤ dt).

    True = Risk-On (بورس بالای MA200)، False = Risk-Off، None = داده کافی نیست.
    """
    hist = px.loc[:dt]
    if len(hist) < ma_window:
        return None
    ma = hist.iloc[-ma_window:].mean()
    return bool(hist.iloc[-1] >= ma)


def ml_vs_gold_signal(ml_scores: Optional[pd.DataFrame],
                      dt: pd.Timestamp) -> Optional[bool]:
    """سیگنال ML: آیا امتیاز سبد سهام از مومنتوم طلا قوی تر است؟

    True = Risk-On (ML سهام را ترجیح می دهد)، False = Risk-Off،
    None = ML در دسترس نیست (fallback به MA200).
    """
    if ml_scores is None or dt not in ml_scores.index:
        return None
    row = ml_scores.loc[dt]
    if row.isna().all():
        return None
    tse = float(row.get(C.ASSET_TSE, np.nan))
    gold = float(row.get(C.ASSET_GOLD, np.nan))
    if np.isnan(tse) or np.isnan(gold):
        return None
    return tse > gold


def drawdown_guard_triggered(equity_now: float, peak: float,
                             guard: float = C.MAX_DRAWDOWN_GUARD) -> bool:
    """آیا افت از اوج از آستانهٔ محافظ گذشته است؟ (causal با equity تا امروز)."""
    if peak <= 0:
        return False
    return (peak - equity_now) / peak > guard


def risk_off_weights(base: Dict[str, float],
                     cash_buffer: float = C.CASH_BUFFER,
                     switch: float = RISK_OFF_SWITCH) -> Dict[str, float]:
    """Risk-Off: سهم سهام به طلا سوییچ می شود — نقد تغییر نمی کند.

    فلسفه: «نه نقد بی بازده، بلکه طلای سودآور». بازار ایران در ریزش ها معمولاً
    طلا/دلار رشد می کند (پناهگاه واقعی). پس Exposure ریسکی کم می شود ولی
    سرمایه بی کار نمی ماند.

    switch: کسری از سهم TSE که به GOLD منتقل می شود. بافر نقد و بقیهٔ
    دارایی ها (USD و …) طبق روند پایه حفظ می شوند.
    """
    w = {a: base.get(a, 0.0) for a in C.ASSETS}
    tse = w.get(C.ASSET_TSE, 0.0)
    moved = tse * switch
    w[C.ASSET_TSE] -= moved
    w[C.ASSET_GOLD] += moved
    return w


def rotation_weights(px: pd.Series, rets_tail: pd.DataFrame,
                     base_weights: Dict[str, float],
                     equity_now: float, peak: float,
                     ml_scores: Optional[pd.DataFrame],
                     dt: pd.Timestamp,
                     ma_window: int = 200,
                     require_gold_switch: bool = True) -> Dict[str, float]:
    """تصمیم Risk-On/Off و بازگشت وزن نهایی.

    اولویت سیگنال ها:
      1. Drawdown Guard فعال → Risk-Off (محافظه کارانه ترین).
      2. ML اگر در دسترس باشد → بر اساس ML؛ در صورت خنثی/عدم دسترسی → MA200.
      3. Risk-Off → سوئیچ نقد به طلا (اگر require_gold_switch).
    """
    ma = tse_ma200_signal(px, dt, ma_window)
    ml = ml_vs_gold_signal(ml_scores, dt)
    dd = drawdown_guard_triggered(equity_now, peak)

    # تعیین رژیم: DD guard یا MA (MA اولویت محور؛ ML در صورت موجود بودن)
    if dd:
        risk_on = False
        reason = "DD_GUARD"
    elif ml is not None:
        risk_on = bool(ml)
        reason = "ML"
    elif ma is not None:
        risk_on = bool(ma)
        reason = "MA200"
    else:
        risk_on = True          # داده کمتر از ۲۰۰ روز: خنثی/مدارا
        reason = "WARMUP"

    if risk_on:
        return dict(base_weights)

    # Risk-Off: سوئیچ به طلا (به جای نقد ماندن)
    if require_gold_switch:
        return risk_off_weights(base_weights)
    # اگر سوئیچ غیرفعال باشد: فقط سهام را کم کن و نقد را نگه دار (رفتار قدیمی)
    w = {a: base_weights.get(a, 0.0) for a in C.ASSETS}
    w[C.ASSET_TSE] *= 0.3
    w[C.ASSET_CASH] = w.get(C.ASSET_CASH, 0.0) + 0.7 * base_weights.get(
        C.ASSET_TSE, 0.0)
    return w


if __name__ == "__main__":
    import data_engine as de
    data = de.load_all()
    px, rets = data["px"], data["rets"]
    from allocator import momentum_weights
    dt = px.index[300]
    base = momentum_weights(rets.loc[:dt])
    print("MA200 @ bar 300:", tse_ma200_signal(px[C.ASSET_TSE], dt))
    w_on = rotation_weights(px[C.ASSET_TSE], rets.loc[:dt], base,
                            equity_now=100, peak=100, ml_scores=None, dt=dt)
    w_off = rotation_weights(px[C.ASSET_TSE], rets.loc[:dt], base,
                             equity_now=70, peak=100, ml_scores=None, dt=dt)
    print("Risk-ON  weights:", {k: round(v, 3) for k, v in w_on.items()})
    print("Risk-OFF weights:", {k: round(v, 3) for k, v in w_off.items()})
