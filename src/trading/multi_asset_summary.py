"""
multi_asset_summary.py — خلاصهٔ نهایی مقایسهٔ چند-دارایی (MULTI_ASSET_SUMMARY.json).
====================================================================================
سه ستون مقایسه روی بازهٔ ۲۰۲۲-۲۰۲۵ با شرایط اجرای صادقانه (تأخیر T+1):
  1. Rotation (MA200 + Drawdown-Guard، سوییچ TSE↔طلا در Risk-Off)
  2. Momentum-only (بدون لایه rotation — صرفاً تخصیص روند)
  3. خرید-و-نگه‌دار: طلای خالص و سبد هم‌وزن TSE

هر دو حالت عادی (×۱.۰) و استرس شدید (هزینه ×۲ + فریز ۲۰٪/۳روز) گزارش
می‌شوند تا مشخص شود آیا ادعای سودآوری زیر بدترین شرایط هم پایدار می‌ماند.

خروجی: .cache/trading/MULTI_ASSET_SUMMARY.json
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

import config as C
import data_engine as de
from backtester import perf_stats
from main import run_momentum_only
from rotation_backtest import run_rotation_only

OUT = C.OUT_DIR
YEARS = C.YEARS
REBAL = C.REBALANCE_DAYS


def buy_hold(px: pd.Series, years: list) -> dict:
    """آمار خرید-و-نگه‌دار روی بازهٔ سال‌های داده‌شده (بدون هزینه)."""
    s = px[px.index.year.isin(years)].ffill()
    s = s[s > 0]
    return perf_stats(s)


def _core(st: dict) -> dict:
    """فقط ستون‌های کلیدی آمار برای خلاصهٔ فشرده."""
    return {k: st.get(k) for k in
            ("cum_pct", "ann_pct", "maxdd_pct", "sharpe", "sortino",
             "calmar", "win_rate_pct", "total_cost_pct")}


def main() -> int:
    t0 = time.time()
    data = de.load_all()
    px = data["px"]

    # ---------- 1. Rotation ----------
    rot = run_rotation_only(data, YEARS, rebalance=REBAL, use_risk=True,
                            execution_delay=1, cost_multiplier=1.0)
    rot_ext = run_rotation_only(data, YEARS, rebalance=REBAL, use_risk=True,
                                execution_delay=1, cost_multiplier=2.0,
                                freeze_prob=C.FREEZE_PROB,
                                freeze_extra_delay=C.FREEZE_EXTRA_DELAY)

    # ---------- 2. Momentum-only (بدون rotation) ----------
    mom = run_momentum_only(data, YEARS, rebalance=REBAL, use_risk=True,
                            execution_delay=1, cost_multiplier=1.0)
    mom_ext = run_momentum_only(data, YEARS, rebalance=REBAL, use_risk=True,
                                execution_delay=1, cost_multiplier=2.0,
                                freeze_prob=C.FREEZE_PROB,
                                freeze_extra_delay=C.FREEZE_EXTRA_DELAY)

    # ---------- 3. Buy & Hold ----------
    bh = {name: buy_hold(px[col], YEARS) for name, col in
          (("tse_equal_weight", C.ASSET_TSE), ("pure_gold", C.ASSET_GOLD),
           ("usd", C.ASSET_USD))}

    # ---------- جدول سال‌به‌سال rotation vs momentum ----------
    rows = []
    for Y in YEARS:
        row = {"year": Y}
        for tag, res in (("rotation", rot), ("momentum", mom)):
            eq = res["equity"]
            seg = eq[eq.index.year == Y]
            row[f"{tag}_pct"] = (round(float(seg.iloc[-1] / seg.iloc[0] - 1)
                                       * 100, 1) if len(seg) > 2 else None)
        rows.append(row)

    summary = {
        "title": "Multi-Asset Rotation (Risk-On/Off: TSE vs Gold) — خلاصهٔ نهایی",
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "years": YEARS,
        "rebalance_days": REBAL,
        "execution": {
            "delay_days": 1,
            "signal": "MA200 سهام + Drawdown-Guard (ML اختیاری، پیش‌فرض خاموش)",
            "gold_switch": "Risk-Off: ۱۰۰٪ سهم TSE به طلا منتقل می‌شود",
            "cost_basis": "کارمزد + اسلیپج هر دارایی + gap penalty شبانه",
        },
        "stress_scenarios": {
            "baseline": "کارمزد ×۱.۰، بدون فریز",
            "extreme": f"کارمزد ×۲.۰ + فریز {int(C.FREEZE_PROB*100)}٪ "
                       f"سفارش‌ها با {C.FREEZE_EXTRA_DELAY} روز تأخیر",
        },
        "rotation": {
            "baseline": _core(rot["stats"]),
            "extreme_stress": _core(rot_ext["stats"]),
            "survives_extreme": bool(rot_ext["stats"]["cum_pct"] > 0
                                     and rot_ext["stats"]["sharpe"] > 0),
        },
        "momentum_only": {
            "baseline": _core(mom["stats"]),
            "extreme_stress": _core(mom_ext["stats"]),
            "survives_extreme": bool(mom_ext["stats"]["cum_pct"] > 0
                                     and mom_ext["stats"]["sharpe"] > 0),
        },
        "buy_hold": {k: _core(v) for k, v in bh.items()},
        "yearly": rows,
        "verdict": {
            "rotation_beats_momentum_baseline":
                bool(rot["stats"]["sharpe"] > mom["stats"]["sharpe"]),
            "rotation_survives_extreme":
                bool(rot_ext["stats"]["cum_pct"] > 0),
            "ml_layer": "خاموش (بدون سود معنادار در آزمون‌های قبلی)",
            "honest_note": (
                "اعداد با اجرای صادقانه (تأخیر T+1، هزینهٔ کامل) به‌دست آمده‌اند؛ "
                "بدون هیچ‌گونه look-ahead. طلای خالص در این بازه از هر استراتژی "
                "بازده بیشتری داشته ولی نوسان/نقدشوندگی متفاوتی نیز دارد."),
        },
        "runtime_s": round(time.time() - t0, 1),
    }

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "MULTI_ASSET_SUMMARY.json"
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                    encoding="utf-8")

    print("=" * 88)
    print("  MULTI-ASSET SUMMARY — Rotation vs Momentum vs Buy&Hold (2022-2025)")
    print("=" * 88)
    print(f"  ROTATION  baseline: {_core(rot['stats'])}")
    print(f"  ROTATION  extreme : {_core(rot_ext['stats'])}")
    print(f"  MOMENTUM  baseline: {_core(mom['stats'])}")
    print(f"  MOMENTUM  extreme : {_core(mom_ext['stats'])}")
    for k, v in bh.items():
        print(f"  B&H {k:<18}: {_core(v)}")
    print("-" * 88)
    print("  YEARLY:", rows)
    print(f"  → {path}  ({summary['runtime_s']}s)")
    print("=" * 88)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
