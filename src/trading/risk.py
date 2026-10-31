"""
risk.py — لایه مدیریت ریسک روی سبد (vol-targeting + drawdown guard).
======================================================================
این لایه «پتوش ایمنی» است: بعد از اینکه تخصیص‌دهنده وزن خام را داد، اینجا
  1. Vol-scaling: اگر نوسان اخیر سبد از هدف (VOL_TARGET) بیشتر شد، کل
     Exposure به‌نسبت کاهش می‌یابد (بقیه می‌رود سر نقد).
  2. Drawdown guard: اگر افت تجمعی از اوج از آستانه (MAX_DRAWDOWN_GUARD)
     گذشت، Exposure موقتاً نصف می‌شود تا سبد نفس بکشد.

درس Phase-9 پروژه: کاهش Drawdown بدون از دست دادن بازده، قابل اعتمادترین
ارزش افزودهٔ یک لایه ریسک است. اینجا همان منطق را روی سبد چند-دارایی
پیاده می‌کنیم.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config as C


class RiskOverlay:
    """مدیر ریسک با حفظ وضعیت اوج و Exposure فعلی."""

    def __init__(self, vol_target: float = C.VOL_TARGET,
                 dd_guard: float = C.MAX_DRAWDOWN_GUARD):
        self.vol_target = vol_target
        self.dd_guard = dd_guard
        self.peak = -np.inf
        self.guard_active = False

    def apply(self, w: Dict[str, float], port_ret_recent: pd.Series,
              equity_now: float) -> Tuple[Dict[str, float], Dict]:
        """کاهش Exposure بر اساس نوسان و افت؛ بازگشت (وزن نهایی، اطلاعات)."""
        # 1) نوسان اخیر سبد (از بازده‌های اخیر با وزن فعلی تخمین زده می‌شود)
        info = {}
        scale = 1.0
        if len(port_ret_recent) >= 20:
            vol = float(port_ret_recent.tail(20).std() * np.sqrt(252))
            info["realized_vol"] = round(vol, 3)
            if vol > self.vol_target and vol > 1e-6:
                scale = min(1.0, self.vol_target / vol)
        else:
            info["realized_vol"] = None

        # 2) drawdown guard بر اساس equity
        self.peak = max(self.peak, equity_now)
        dd = (self.peak - equity_now) / self.peak if self.peak > 0 else 0.0
        info["drawdown"] = round(dd, 4)
        if dd > self.dd_guard:
            self.guard_active = True
            scale *= 0.5                      # در افت عمیق، نصف Exposure
        elif dd < self.dd_guard * 0.5:
            self.guard_active = False          # بازیابی تدریجی

        # اعمال scale: وزن‌های غیرنقد ضرب در scale می‌شوند، بقیه → نقد
        out = {a: w.get(a, 0.0) for a in C.ASSETS}
        cash_add = 0.0
        for a in out:
            if a != C.ASSET_CASH:
                reduced = out[a] * scale
                cash_add += out[a] - reduced
                out[a] = reduced
        out[C.ASSET_CASH] = out.get(C.ASSET_CASH, 0.0) + cash_add
        info["exposure_scale"] = round(scale, 3)
        return out, info


if __name__ == "__main__":
    # تست سریع: افت شدید باید Exposure را نصف کند
    ro = RiskOverlay()
    w = {C.ASSET_GOLD: 0.5, C.ASSET_TSE: 0.4, C.ASSET_CASH: 0.1}
    rets = pd.Series(np.random.default_rng(0).normal(0, 0.05, 30))
    out, info = ro.apply(w, rets, equity_now=70.0)  # اوج فرضی ۱۰۰
    print("guarded weights:", {k: round(v, 3) for k, v in out.items()})
    print("info:", info)
