"""
risk_5m.py — لایه مدیریت ریسک برای سیستم ۵-دقیقه ای.
=======================================================================
تکمیل لایه allocator با سه conserved-overlay:
  ۱. Dynamic Trailing Stop-Loss (درmediately poistion zadan):
     هر سهم اگر از خرید-(آخرین اوج) حد مجouzdd (مثلاً ۸٪) پایین بیاید → خارج شدن.
  ۲. Portfolio Drawdown Guard:
     اگر افت تجمعی سبد از اوج > آستانه (مثلاً ۱۲٪) → Exposure را کاهش/نیمه کردن.
  ۳. Volatility Targeting:
     نوسان اخیر سبد راometry萨目 조정 (Volume Target ۳۰٪ سالانه).

همه چیز trailing/causal است. هیچ-look-ahead وجود ندارد.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config_5m as C


# ---------------------------------------------------------------------------
# ۱. Portfolio-Level Drawdown Guard
# ---------------------------------------------------------------------------
class DrawdownGuard:
    """
    محافظت از سبد در برابر افت تجمعی.
    اگر equity از اوج بیشتر از آستانه افت کرد → Exposure را half می کند.
    """

    def __init__(self, max_dd: float = C.MAX_DRAWDOWN_GUARD,
                 scale: float = 0.5):
        self.max_dd = max_dd
        self.scale = scale
        self.peak = -np.inf
        self.active = False

    def update(self, equity_now: float) -> float:
        """
        بازگشت: exposure_scale در [scale, 1.0].
        اگر dd > max_dd → scale (مثلاً 0.5)، در غیر این صورت 1.0.
        """
        self.peak = max(self.peak, equity_now)
        if self.peak <= 0:
            return 1.0
        dd = (self.peak - equity_now) / self.peak
        self.active = dd > self.max_dd
        if self.active:
            return self.scale
        # بازگشت تدریجی به ۱ وقتی dd < max_dd/۲
        if dd < self.max_dd * 0.5:
            self.active = False
        return 1.0


# ---------------------------------------------------------------------------
# ۲. Volatility Targeting (سطوح سبد)
# ---------------------------------------------------------------------------
class VolTarget:
    """
    اگر نوسان réalisé سبد (از بازده های اخیر) از VOL_TARGET بیشتر شود،
    کل Exposure را به نسبت کاهش می دهد (بقیه → نقد).
    """

    def __init__(self, target: float = C.VOL_TARGET, window: int = 60):
        self.target = target
        self.window = window

    def scale(self, port_ret_recent: pd.Series) -> float:
        """بازگشت: ضریب نمایش ده Exposure در [0, 1] — causal (داده های گذشته)."""
        if len(port_ret_recent) < self.window:
            return 1.0
        # نوسان سالانه از بازده ۵-دقیقه ای: ضرب در √(252×78)
        vol = float(port_ret_recent.tail(self.window).std() * np.sqrt(252 * 78))
        if vol > self.target and vol > 1e-6:
            return float(min(1.0, self.target / vol))
        return 1.0


# ---------------------------------------------------------------------------
# ۳. Per-Stock Dynamic Trailing Stop-Loss
# ---------------------------------------------------------------------------
class TrailingStopLoss:
    """
    پیگیری اوج قیمت هر سهم بعد از ورود (High-Watermark).
    اگر قیمت فعلی از آخرین اوج بیشتر از `stop_pct` پایین بیاید → خروج از سهم.
    نکته: برای بک تست باید با قیمتِ جاری (نه سیگنال آینده) آپدیت شود.
    """

    def __init__(self, stop_pct: float = 0.08):
        self.stop_pct = stop_pct
        self.high_watermark: Dict[str, float] = {}
        self.active_positions: Dict[str, bool] = {}

    def update(self, symbol: str, price_now: float,
               in_position: bool) -> bool:
        """
        بازگشت: True یعنی سهم بماند، False یعنی توسط استاپ خارج شود.
        """
        if not in_position:
            self.high_watermark.pop(symbol, None)
            self.active_positions[symbol] = False
            return False

        hwm = self.high_watermark.get(symbol)
        if hwm is None or hwm <= 0 or not np.isfinite(hwm):
            self.high_watermark[symbol] = price_now
            self.active_positions[symbol] = True
            return True

        if price_now > hwm:
            hwm = price_now
            self.high_watermark[symbol] = hwm

        dd_from_peak = (hwm - price_now) / hwm
        if dd_from_peak > self.stop_pct:
            self.active_positions[symbol] = False
            return False
        self.active_positions[symbol] = True
        return True

    def reset(self, symbol: str | None = None):
        if symbol is None:
            self.high_watermark = {}
            self.active_positions = {}
        else:
            self.high_watermark.pop(symbol, None)
            self.active_positions.pop(symbol, None)


# ---------------------------------------------------------------------------
# ۴. یکپارچه سازی: Risk Overlay روی وزن های allocator
# ---------------------------------------------------------------------------
class RiskOverlay5M:
    """
    ترکیب سه لایه: DrawdownGuard + VolTarget + TrailingStopLoss.
    ورودی : وزن خام allocator + قیمت های جاری + بازده های اخیر سبد + equity.
    خروجی : وزن نهایی (پس از ریسک) + dict اطلاعات دیاگنوستیک.
    """

    def __init__(self,
                 max_dd: float = C.MAX_DRAWDOWN_GUARD,
                 vol_target: float = C.VOL_TARGET,
                 stop_loss_pct: float = 0.08,
                 vol_window: int = 60,
                 dd_scale: float = 0.5,
                 enabled: bool = True):
        self.dd_guard = DrawdownGuard(max_dd=max_dd, scale=dd_scale)
        self.vol_target = VolTarget(target=vol_target, window=vol_window)
        self.stop_loss = TrailingStopLoss(stop_pct=stop_loss_pct)
        self.enabled = enabled

    def apply(self,
              w_raw: Dict[str, float],
              prices_now: Dict[str, float],
              port_ret_recent: pd.Series,
              equity_now: float) -> Tuple[Dict[str, float], Dict]:
        """
        اعمال لایه های ریسک روی w_raw. همه ورودی ها trailing هستند.

        params:
            w_raw          : وزن های خام از allocator (جمع ≈ ۱)
            prices_now     : قیمت جاری هر سهم (برای trailing HWM)
            port_ret_recent: بازده های اخیر سبد (برای vol targeting)
            equity_now     : ارزش جاری سبد (برای drawdown guard)
        returns:
            (w_final, info) — w_final جمعش = ۱
        """
        info = {"dd_guard_active": False,
                "dd_scale": 1.0,
                "vol_scale": 1.0,
                "combined_scale": 1.0,
                "stop_loss_hit": []}

        if not self.enabled:
            return dict(w_raw), info

        # --- لایه ۱: Stop-Loss per stock ---
        w_after_sl: Dict[str, float] = {}
        for a, weight in w_raw.items():
            # فقط سهم ها مشمول استاپ هستند (طلا/دلار نه)
            if a not in C.STOCK_SYMBOLS:
                w_after_sl[a] = weight
                continue
            if weight <= 0:
                # سهم از پرتفوی خارج شده → ریست HWM تا ورود بعدی تازه باشد
                w_after_sl[a] = weight
                self.stop_loss.reset(a)
                continue
            price = prices_now.get(a)
            if price is None or not np.isfinite(price) or price <= 0:
                w_after_sl[a] = weight
                continue
            keep = self.stop_loss.update(a, price, in_position=True)
            if keep:
                w_after_sl[a] = weight
            else:
                info["stop_loss_hit"].append(a)
                w_after_sl[a] = 0.0  # استاپ خورد → صفر شد

        # --- لایه ۲: Vol Targeting ---
        vol_scale = self.vol_target.scale(port_ret_recent)
        info["vol_scale"] = round(vol_scale, 4)

        # --- لایه ۳: Drawdown Guard ---
        dd_scale = self.dd_guard.update(equity_now)
        info["dd_scale"] = round(dd_scale, 4)
        info["dd_guard_active"] = bool(self.dd_guard.active)

        # --- ترکیب محافظه کارانه: ضریب نهایی = min(vol, dd) ---
        combined = float(min(vol_scale, dd_scale))
        info["combined_scale"] = round(combined, 4)

        # --- اعمال: فقط دارایی های پرریسک (سهام) × combined؛ کسری → نقد ---
        # فاز ۲: طلا/دلار خودِ سبد دفاعی (ریسک-آف) هستند؛ مقیاس گیری آن ها
        # به نقد یعنی بازگشت به همان باگ «نقد-محور در ریزش» که فاز ۲ حل کرد.
        w_final: Dict[str, float] = {}
        cash_add = 0.0
        for a in C.ASSETS_5M:
            if a == C.ASSET_CASH:
                continue
            wa = w_after_sl.get(a, 0.0)
            if a not in C.STOCK_SYMBOLS:      # ریسک-آف (طلا/دلار) مستثنا
                w_final[a] = wa
                continue
            reduced = wa * combined
            cash_add += wa - reduced
            w_final[a] = reduced
        w_final[C.ASSET_CASH] = w_after_sl.get(C.ASSET_CASH, 0.0) + cash_add

        # نرمال سازی نهایی (ایمن در برابر جمع صفر)
        total = sum(w_final.values())
        if total > 1e-12:
            w_final = {a: w_final[a] / total for a in C.ASSETS_5M}
        else:
            w_final = {a: 0.0 for a in C.ASSETS_5M}
            w_final[C.ASSET_CASH] = 1.0

        return w_final, info

