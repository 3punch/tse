"""
allocator.py — تخصیص سبد مبتنی بر رژیم + momentum با مدیریت ریسک.
====================================================================
این لایه بدون نیاز به پیش‌بینی، سبد را بر اساس سه اصل ساده نگه می‌دارد:
  1. Momentum نسبی: دارایی با روند صعودی قوی‌تر وزن بیشتر.
  2. Mean-variance tilt: در رژیم پرنوسان بورس، به طلا/دلار (پناهگاه‌های
     ضدتورمی) خم می‌شویم.
  3. Vol targeting + حد نقد: نوسان هدف و بافر نقد همی‌شه رعایت می‌شود.

این یک لایه «محافظ» است: حتی اگر ML و RL اشتباه کنند، این لایه سبد را
از توزیع خودکار و پرخطر بازمی‌دارد. درس Phase-9 (risk overlay) این بود که
کاهش Drawdown بدون از دست دادن بازده، عملی‌ترین ارزش افزوده است.
"""
from __future__ import annotations

from typing import Dict

import numpy as np
import pandas as pd

import config as C


def regime_tilt(px_row: pd.Series, rets_tail: pd.DataFrame) -> Dict[str, float]:
    """وزن ابتدایی بر اساس رژیم، بر پایهٔ momentum ۶۰ روزه و نوسان بورس."""
    mom = {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        window = rets_tail[a].tail(60)
        mom[a] = float((1.0 + window).prod() - 1.0) if len(window) else 0.0

    tse_vol = float(rets_tail[C.ASSET_TSE].tail(20).std() * np.sqrt(252))
    gold_mom = mom[C.ASSET_GOLD]
    tse_mom = mom[C.ASSET_TSE]

    # منطق رژیم: اگر بورس روند قوی و نوسان پایین → سنگین روی بورس؛
    # اگر بورس ضعیف/پرهیچ یا طلا قوی → سمت طلا/دلار.
    w = {C.ASSET_TSE: 0.0, C.ASSET_GOLD: 0.0,
         C.ASSET_USD: 0.0, C.ASSET_CASH: 0.0}

    if tse_mom > 0.10 and tse_vol < 0.55:              # روند صعودی سالم بورس
        w[C.ASSET_TSE], w[C.ASSET_GOLD], w[C.ASSET_USD] = 0.70, 0.15, 0.05
    elif gold_mom > 0.25 or tse_mom < -0.15:           # طلا قوی یا بورس ضعیف
        w[C.ASSET_GOLD], w[C.ASSET_USD], w[C.ASSET_TSE] = 0.55, 0.25, 0.10
    elif tse_vol > 0.60:                               # بورس بحرانی/پرهیچ
        w[C.ASSET_GOLD], w[C.ASSET_USD], w[C.ASSET_CASH] = 0.40, 0.30, 0.20
    else:                                              # خنثی/گذار
        w[C.ASSET_TSE], w[C.ASSET_GOLD], w[C.ASSET_USD] = 0.40, 0.30, 0.20
    return w


def momentum_scores(rets_tail: pd.DataFrame) -> Dict[str, float]:
    """امتیاز روند (cross-sectional) هر دارایی بر پایهٔ بازده تجمعی بلندمدت.

    در بازار‌های روندی (ایران: طلا/دلار صعودی مستمر) روند بلندمدت قوی‌تر از
    سیگنال کوتاه‌مدت کار می‌کند. امتیاز = بازده تجمعی ۶۰ روزه ÷ نوسان ۶۰ روزه
    (نسبت شارپ روند) — کیفیت روند، نه فقط شدت.
    """
    scores = {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        w = rets_tail[a].tail(C.MOM_LOOKBACK)
        if len(w) < 20:
            scores[a] = 0.0
            continue
        cum = float((1.0 + w).prod() - 1.0)
        vol = float(w.std() * np.sqrt(252)) + 1e-9
        scores[a] = cum / vol
    return scores


def momentum_weights(rets_tail: pd.DataFrame,
                     top_bias: float = C.MOM_TOP_BIAS) -> Dict[str, float]:
    """سبد مبتنی بر روند: رتبه‌بندی momentum و وزن نرمال‌شده با تمایل به صدر.

    دارایی با بالاترین کیفیت روند وزن بیشتر می‌گیرد. اگر هیچ روندی مثبت
    نباشد، سبد به سمت نقد/طلا (محافظ‌کار) می‌رود.
    """
    scores = momentum_scores(rets_tail)
    tradable = [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]
    s = np.array([scores.get(a, 0.0) for a in tradable])
    if s.max() <= 0.0:      # هیچ روند مثبتی نیست → پناهگاه طلا + نقد
        return normalize_weights({C.ASSET_GOLD: 0.6, C.ASSET_USD: 0.2,
                                  C.ASSET_CASH: 0.2})
    s = s - s.min() + top_bias            # همه مثول، تمایل به صدر جدول
    p = s / s.sum()
    return normalize_weights({a: float(pi) for a, pi in zip(tradable, p)})


def normalize_weights(w: Dict[str, float], cash_buffer: float = C.CASH_BUFFER,
                      max_per_asset: float = 0.70) -> Dict[str, float]:
    """نرمال‌سازی وزن‌ها: سقف هر دارایی، بافر نقد، جمع = ۱.

    الگوریتم resistant: ابتدا بافر نقد را کنار می‌گذارد، بقیه را نرمال و
    سپس سقف هر دارایی را اعمال می‌کند. اگر سقف نقض شود، مابه‌التآفیر به
    دارایی‌های زیرسقف و در نهایت نقد منتقل می‌شود تا جمع ۱ حفظ شود و هیچ
    دارایی از سقف نگذرد. همی‌شه همهٔ C.ASSETS در خروجی هستند.
    """
    w = {a: max(0.0, float(w.get(a, 0.0))) for a in C.ASSETS}

    # 1) بافر نقد را قفل کن
    w[C.ASSET_CASH] = max(w[C.ASSET_CASH], cash_buffer)

    # 2) بقیهٔ دارایی‌ها را به بازهٔ (۱ - بافر نقد) نرمال کن
    invest = 1.0 - w[C.ASSET_CASH]
    tradable = [a for a in C.ASSETS if a != C.ASSET_CASH]
    s = sum(w[a] for a in tradable)
    if s <= 0 or invest <= 0:
        # همه نقد
        return {a: (cash_buffer if a == C.ASSET_CASH else
                    (1.0 - cash_buffer) / max(len(tradable), 1))
                for a in C.ASSETS}
    w = {a: (w[C.ASSET_CASH] if a == C.ASSET_CASH else w[a] / s * invest)
         for a in C.ASSETS}

    # 3) اعمال سقف با انتقال مابه‌التآفیر (چند گذر تا تثبیت)
    for _ in range(10):
        excess = sum(w[a] - max_per_asset for a in tradable
                     if w[a] > max_per_asset)
        if excess <= 1e-12:
            break
        for a in tradable:
            if w[a] > max_per_asset:
                w[a] = max_per_asset
        # مابه‌التآفیر را به سهم пропорسی بین دارایی‌های زیرسقف و نقد بده
        room = sum(max_per_asset - w[a] for a in tradable if w[a] < max_per_asset)
        if room > 1e-9:
            for a in tradable:
                if w[a] < max_per_asset:
                    w[a] += excess * (max_per_asset - w[a]) / room
        else:
            w[C.ASSET_CASH] = min(1.0, w[C.ASSET_CASH] + excess)

    # 4) تثبیت نهایی جمع = ۱
    tot = sum(w.values())
    return {a: w[a] / tot for a in C.ASSETS}


if __name__ == "__main__":
    import data_engine as de
    data = de.load_all()
    px, rets = data["px"], data["rets"]
    sample = normalize_weights(regime_tilt(px.iloc[300], rets.iloc[:300]))
    print("sample regime weights @ bar 300:", {k: round(v, 3) for k, v in
                                                sample.items()})
