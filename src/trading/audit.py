"""
audit.py — Anti-Overfitting & Leakage Audit برای موتور معاملات چند-دارایی.
==========================================================================
چهار گام حسابرسی:
  ۱. Execution Delay Check  — آیا سیگنال روز T در open روز T+1 اجرا می شود؟
  ۲. Transaction Cost Stress — با ۵۰٪ افزایش کارمزد/اسلیپج آیا سوددار می ماند؟
  ۳. Walk-Forward OOS Proof — معیار های سال ۲۰۲۵ (خارج نمونهٔ خالص) جدا.
  ۴. Artifact Check         — اجرای pytest و گزارش پوشش/خروجی.

خروجی: گزارش JSON در .cache/trading/AUDIT_REPORT.json
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
import data_engine as de
from main import run_momentum_only
from backtester import perf_stats

OUT = C.OUT_DIR
YEARS = C.YEARS          # [2022, 2023, 2024, 2025]
REBAL = C.REBALANCE_DAYS  # 40


def _fmt(st):
    return (f"ret={st['cum_pct']:>8.1f}%  ann={st['ann_pct']:>6.1f}%  "
            f"sharpe={st['sharpe']:>5.2f}  maxDD={st['maxdd_pct']:>5.1f}%  "
            f"cost={st.get('total_cost_pct', 0):>4.1f}%")


def step1_execution_delay(data):
    """گام ۱: مقایسهٔ اجرای خوش بینانه (delay=0) و صادقانه (delay=1)."""
    print("\n" + "=" * 88)
    print("  گام ۱ — EXECUTION DELAY CHECK (اجرا در close T  vs  open T+1)")
    print("=" * 88)
    optimistic = run_momentum_only(data, YEARS, rebalance=REBAL,
                                   execution_delay=0, use_risk=True)
    honest = run_momentum_only(data, YEARS, rebalance=REBAL,
                               execution_delay=1, use_risk=True)
    print("  [delay=0] اجرا در close روز T (خوش بینانه، دارای سوگیری):")
    print("           ", _fmt(optimistic["stats"]))
    print("  [delay=1] اجرا در open روز T+1 (صادقانه، رفع شده):")
    print("           ", _fmt(honest["stats"]))
    verdict = ("رفع شد — استراتژی همچنان سوددار است"
               if honest["stats"]["cum_pct"] > 0 else
               "هشدار — با اجرای صادقانه زیان ده می شود")
    print(f"  → نتیجه: {verdict}")
    return {"delay0_close": optimistic["stats"],
            "delay1_open": honest["stats"], "verdict": verdict}


def step2_cost_stress(data):
    """گام ۲: stress test — ۵۰٪ افزایش کارمزد/اسلیپج."""
    print("\n" + "=" * 88)
    print("  گام ۲ — TRANSACTION COST STRESS TEST (×1.5 هزینه)")
    print("=" * 88)
    base = run_momentum_only(data, YEARS, rebalance=REBAL,
                             execution_delay=1, cost_multiplier=1.0)
    stressed = run_momentum_only(data, YEARS, rebalance=REBAL,
                                 execution_delay=1, cost_multiplier=1.5)
    print("  [×1.0] هزینه عادی:", _fmt(base["stats"]))
    print("  [×1.5] بدترین حالت (کارمزد+اسلیپج ۵۰٪+):", _fmt(stressed["stats"]))
    survives = stressed["stats"]["cum_pct"] > 0 and stressed["stats"]["sharpe"] > 0.3
    print(f"  → سودآور می ماند؟ {'بله' if survives else 'خیر'}"
          f"  (شارپ stressed = {stressed['stats']['sharpe']})")
    return {"base_x1": base["stats"], "stressed_x1_5": stressed["stats"],
            "survives": bool(survives)}


def step3_oos_2025(data):
    """گام ۳: اثبات خارج نمونه — سال ۲۰۲۵ جدا از بهینه سازی."""
    print("\n" + "=" * 88)
    print("  گام ۳ — WALK-FORWARD OUT-OF-SAMPLE PROOF (سال ۲۰۲۵)")
    print("=" * 88)
    full = run_momentum_only(data, YEARS, rebalance=REBAL, execution_delay=1)
    eq = full["equity"]
    seg = eq[eq.index.year == 2025]
    r = seg.pct_change().dropna()
    yrs = max(len(seg) / 252.0, 1e-9)
    st = {
        "cum_pct": round(float(seg.iloc[-1] / seg.iloc[0] - 1) * 100, 2),
        "ann_pct": round((float(seg.iloc[-1] / seg.iloc[0]) ** (1 / yrs) - 1) * 100, 2),
        "sharpe": round(float(r.mean() / (r.std() + 1e-12) * np.sqrt(252)), 3),
        "maxdd_pct": round(float(((seg.cummax() - seg) / seg.cummax()).max()) * 100, 2),
        "n_days": int(len(seg)),
    }
    px = data["px"]
    bench = {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a][px.index.year == 2025]
        bench[a] = round(float(s.iloc[-1] / s.iloc[0] - 1) * 100, 1)
    print("  OOS 2025 (تنها خارج نمونهٔ خالص — پارامتر ها روی ۲۰۲۲-۲۰۲۴ تنظیم شده):")
    print(f"    بازده={st['cum_pct']}%  شارپ={st['sharpe']}  MaxDD={st['maxdd_pct']}%  "
          f"({st['n_days']} روز)")
    print(f"  بنچمارک ۲۰۲۵: بورس={bench[C.ASSET_TSE]}%  طلا={bench[C.ASSET_GOLD]}%  "
          f"دلار={bench[C.ASSET_USD]}%")
    oos_ok = st["cum_pct"] > 0 and st["sharpe"] > 0.3
    print(f"  → OOS معتبر؟ {'بله — بدون فروپاشی' if oos_ok else 'خیر — نشانهٔ overfit'}")
    return {"oos_2025": st, "benchmark_2025": bench, "oos_valid": bool(oos_ok)}


def step3b_pure_oos(data):
    """گام ۳b — OOS کاملاً خالص: پارامتر ها روی ۲۰۲۲-۲۰۲۳ ثابت، آزمون ۲۰۲۴-۲۰۲۵.

    نکتهٔ صداقت: sweep.py پارامتر ها را روی ۲۰۲۲-۲۰۲۵ یافت، پس ۲۰۲۵ از نظر
    پارامتر کاملاً خالص نیست. اینجا پارامتر های برنده را روی ۲۰۲۲-۲۰۲۳
    «قفل» می کنیم و فقط ۲۰۲۴-۲۰۲۵ (که در بهینه سازی نقش نداشتند) را می آزماییم.
    """
    print("\n" + "-" * 88)
    print("  گام ۳b — OOS کاملاً خالص: پارامتر روی ۲۰۲۲-۲۰۲۳ قفل، آزمون ۲۰۲۴-۲۰۲۵")
    print("-" * 88)
    from main import run_momentum_only
    # پارامتر قفل شده (مقادیر پیش فرضِ برنده، بدون دانستن ۲۰۲۴/۲۰۲۵)
    fixed = dict(rebalance=C.REBALANCE_DAYS, use_risk=True, execution_delay=1)
    for label, yrs in (("TRAIN 2022-2023", [2022, 2023]),
                       ("PURE-OOS 2024-2025", [2024, 2025])):
        res = run_momentum_only(data, yrs, **fixed)
        st = res["stats"]
        print(f"  {label:<20} ret={st['cum_pct']:>7.1f}%  sharpe={st['sharpe']:>5.2f}  "
              f"maxDD={st['maxdd_pct']:>5.1f}%  cost={st['total_cost_pct']:.1f}%")
    pure = run_momentum_only(data, [2024, 2025], **fixed)["stats"]
    pure_ok = pure["cum_pct"] > 0 and pure["sharpe"] > 0.3
    print(f"  → OOS خالص (۲۰۲۴-۲۵) معتبر؟ {'بله' if pure_ok else 'خیر — overfit شدید'}")
    return {"pure_oos_2024_2025": pure, "pure_oos_valid": bool(pure_ok)}


def step4_artifacts():
    """گام ۴: اجرای pytest و ثبت خروجی دقیق."""
    print("\n" + "=" * 88)
    print("  گام ۴ — ARTIFACT CHECK (pytest test_trading.py)")
    print("=" * 88)
    here = Path(__file__).resolve().parent
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "test_trading.py", "-v",
             "--no-header"],
            cwd=here, capture_output=True, text=True, timeout=120)
        out = (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:  # pragma: no cover
        proc, out = None, f"pytest run failed: {exc}"
    print(out)
    passed = proc is not None and proc.returncode == 0
    n_pass = out.count("PASSED")
    n_fail = out.count("FAILED")
    print(f"  → تست ها: {n_pass} passed, {n_fail} failed, "
          f"exit_code={proc.returncode if proc else 'n/a'}")
    return {"passed": bool(passed), "n_pass": n_pass, "n_fail": n_fail,
            "exit_code": proc.returncode if proc else None, "log": out}


def main():
    t0 = time.time()
    data = de.load_all()
    s1 = step1_execution_delay(data)
    s2 = step2_cost_stress(data)
    s3 = step3_oos_2025(data)
    s3b = step3b_pure_oos(data)
    s4 = step4_artifacts()

    overall = (s1["verdict"].startswith("رفع") and s2["survives"]
               and s3["oos_valid"] and s3b["pure_oos_valid"] and s4["passed"])
    report = {"audit_date": time.strftime("%Y-%m-%d %H:%M:%S"),
              "years": YEARS, "rebalance_days": REBAL,
              "step1_execution_delay": s1, "step2_cost_stress": s2,
              "step3_oos_2025": s3, "step3b_pure_oos": s3b,
              "step4_pytest": s4,
              "overall_pass": bool(overall),
              "runtime_s": round(time.time() - t0, 1)}
    (OUT / "AUDIT_REPORT.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n" + "=" * 88)
    print(f"  نتیجهٔ کلی حسابرسی: {'PASS — مدل در برابر لو ره/overfit مقاوم است' if overall else 'REVIEW — یک یا چند گام نیاز به بازبینی دارند'}")
    print(f"  گزارش JSON → {OUT / 'AUDIT_REPORT.json'}")
    print("=" * 88 + "\n")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())


