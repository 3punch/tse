"""
final_stress.py — آزمون استرس شدید + جدول مقایسهٔ بنچمارک (پایان فاز).
=========================================================================
۱. Extreme Cost Stress:
     • هزینه ×۲.۰ (کارمزد/اسلیپج دوبرابر)
     • فریز نقدشوندگی: ۲۰٪ سفارش‌ها با ۳ روز تأخیر اجرا
   گزارش CAGR، شارپ، MaxDD در این شرایط شدید.

۲. Benchmark Comparison Export:
     جدول سال‌به‌سال (۲۰۲۲-۲۰۲۵) سه ستون:
       • Strategy (momentum + risk، اجرای صادقانه)
       • Pure Gold ETF (Ayar عیار)
       • Equal-Weight TSE (سبد هم‌وزن ۲۰ سهم)
     خروجی CSV + Markdown.

خروجی: .cache/trading/EXTREME_STRESS.json + BENCHMARK_COMPARISON.{csv,md}
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
import data_engine as de
from main import run_momentum_only
from rotation_backtest import run_rotation_only
from backtester import perf_stats

OUT = C.OUT_DIR
YEARS = C.YEARS
REBAL = C.REBALANCE_DAYS
AYAR_CSV = C.CACHE / "phase12" / "Ayar_etf.csv"
GOLD_REAL_CSV = C.GOLD_CSV      # طلای آزاد واقعی (کامل ۲۰۱۸-۲۰۲۶)


def load_gold_etf() -> pd.Series:
    """سری قیمت طلای خالص برای بنچمارک «Pure Gold ETF».

    ابتدا Ayar_etf.csv (صندوق عیار) بررسی می‌شود؛ اگر پوشش/کیفیت آن برای
    کل بازهٔ ۲۰۲۲-۲۰۲۵ کافی نبود (نمونهٔ موجود فقط ۲۰۲۲-۲۰۲۳ و تثبیت‌شده
    است)، به gold_real.csv (طلای آزاد واقعی و کامل) برمی‌گردیم — این دقیق‌تر
    و قابل‌دفاع‌تر است. یک‌بار هزینهٔ رفت‌وبرگشت طلا در TOTAL لحاظ می‌شود.
    """
    try:
        a = pd.read_csv(AYAR_CSV)
        col = "close" if "close" in a.columns else a.columns[1]
        s = pd.Series(pd.to_numeric(a[col], errors="coerce").values,
                      index=pd.to_datetime(a["date"])).sort_index()
        s = s[s > 0]
        # آیا تمام سال‌های آزمون را با دادهٔ معنادار پوشش می‌دهد؟
        yrs = set(s.index.year)
        if all(Y in yrs for Y in YEARS) and s.nunique() > 50:
            return s.rename("GOLD_ETF")
    except Exception:                                        # pragma: no cover
        pass
    g = pd.read_csv(GOLD_REAL_CSV)
    col = "close" if "close" in g.columns else g.columns[1]
    s = pd.Series(pd.to_numeric(g[col], errors="coerce").values,
                  index=pd.to_datetime(g[g.columns[0]])).sort_index()
    return s[s > 0].rename("GOLD_ETF")


def md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(str(c) for c in cols) + " |",
           "| " + " | ".join("---" for _ in cols) + " |"]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
    return "\n".join(out)


def extreme_stress(data):
    """سناریوی شدید: هزینه ×۲.۰ + فریز نقدشوندگی ۲۰٪/۳روز."""
    print("\n" + "=" * 90)
    print("  EXTREME COST STRESS — هزینه ×۲.۰  +  فریز نقدشوندگی (۲۰٪ سفارش، ۳ روز تأخیر)")
    print("=" * 90)
    base = run_momentum_only(data, YEARS, rebalance=REBAL,
                             execution_delay=1, cost_multiplier=1.0)
    cost2 = run_momentum_only(data, YEARS, rebalance=REBAL,
                              execution_delay=1, cost_multiplier=2.0)
    extreme = run_momentum_only(data, YEARS, rebalance=REBAL,
                                execution_delay=1, cost_multiplier=2.0,
                                freeze_prob=C.FREEZE_PROB,
                                freeze_extra_delay=C.FREEZE_EXTRA_DELAY)

    def row(name, st):
        print(f"  {name:<28} CAGR={st['ann_pct']:>6.1f}%  Sharpe={st['sharpe']:>5.2f}  "
              f"MaxDD={st['maxdd_pct']:>5.1f}%  cum={st['cum_pct']:>7.1f}%  "
              f"cost={st['total_cost_pct']:.1f}%")
    row("Baseline (×1.0, no freeze)", base["stats"])
    row("Cost ×2.0 only", cost2["stats"])
    row("Cost ×2.0 + freeze 20%/3d", extreme["stats"])
    survives = extreme["stats"]["cum_pct"] > 0 and extreme["stats"]["sharpe"] > 0
    print(f"  → در شرایط شدید سودآور می‌ماند؟ {'بله' if survives else 'خیر'}")

    # ---- Multi-Asset Rotation: همان سناریو‌ها با سوییچ TSE↔طلا ----
    rot_base = run_rotation_only(data, YEARS, rebalance=REBAL, use_risk=True,
                                 execution_delay=1, cost_multiplier=1.0)
    rot_ext = run_rotation_only(data, YEARS, rebalance=REBAL, use_risk=True,
                                execution_delay=1, cost_multiplier=2.0,
                                freeze_prob=C.FREEZE_PROB,
                                freeze_extra_delay=C.FREEZE_EXTRA_DELAY)
    row("ROTATION (×1.0, no freeze)", rot_base["stats"])
    row("ROTATION (×2.0 + freeze)", rot_ext["stats"])
    rot_survives = (rot_ext["stats"]["cum_pct"] > 0
                    and rot_ext["stats"]["sharpe"] > 0)
    print(f"  → Rotation در شرایط شدید سودآور می‌ماند؟ "
          f"{'بله' if rot_survives else 'خیر'}")

    return {"baseline": base["stats"], "cost_x2": cost2["stats"],
            "extreme": extreme["stats"], "survives": bool(survives),
            "extreme_equity": extreme["equity"],
            "rotation_baseline": rot_base["stats"],
            "rotation_extreme": rot_ext["stats"],
            "rotation_survives": bool(rot_survives),
            "rotation_equity": rot_ext["equity"]}


def benchmark_table(data, extreme_equity, rotation_equity=None):
    """جدول سال‌به‌سال: Strategy vs Ayar Gold vs Equal-Weight TSE (+Rotation)."""
    print("\n" + "=" * 90)
    print("  BENCHMARK COMPARISON — Strategy vs Gold ETF (Ayar) vs Equal-Weight TSE")
    print("=" * 90)
    px = data["px"]
    gold = load_gold_etf()
    strat_eq = extreme_equity
    rows = []
    for Y in YEARS:
        s_seg = strat_eq[strat_eq.index.year == Y]
        strat_ret = (float(s_seg.iloc[-1] / s_seg.iloc[0] - 1) * 100
                     if len(s_seg) > 2 else np.nan)
        g_seg = gold[gold.index.year == Y]
        gold_ret = (float(g_seg.iloc[-1] / g_seg.iloc[0] - 1) * 100
                    if len(g_seg) > 2 else np.nan)
        t_seg = px[C.ASSET_TSE][px.index.year == Y]
        tse_ret = (float(t_seg.iloc[-1] / t_seg.iloc[0] - 1) * 100
                   if len(t_seg) > 2 else np.nan)
        rot_ret = np.nan
        if rotation_equity is not None and len(rotation_equity) > 2:
            r_seg = rotation_equity[rotation_equity.index.year == Y]
            rot_ret = (float(r_seg.iloc[-1] / r_seg.iloc[0] - 1) * 100
                       if len(r_seg) > 2 else np.nan)
        rows.append({"Year": Y, "Strategy %": round(strat_ret, 1),
                     "Rotation %": round(rot_ret, 1),
                     "Gold ETF (Ayar) %": round(gold_ret, 1),
                     "Equal-Weight TSE %": round(tse_ret, 1)})
    # TOTAL: بازده تجمعی کل بازه؛ برای طلا یک‌بار هزینهٔ رفت‌وبرگشت کم می‌شود
    strat_cum = float(strat_eq.iloc[-1] / strat_eq.iloc[0] - 1) * 100
    g_all = gold.reindex(strat_eq.index).ffill()
    gold_cum = float(g_all.iloc[-1] / g_all.iloc[0] - 1) * 100
    gold_cum_net = (gold_cum / 100.0 - C.round_trip_cost(C.ASSET_GOLD)) * 100.0
    t_all = px[C.ASSET_TSE].reindex(strat_eq.index).ffill()
    tse_cum = float(t_all.iloc[-1] / t_all.iloc[0] - 1) * 100
    rot_cum = np.nan
    if rotation_equity is not None and len(rotation_equity) > 2:
        rot_cum = float(rotation_equity.iloc[-1] / rotation_equity.iloc[0] - 1) * 100
    rows.append({"Year": "TOTAL (cum)", "Strategy %": round(strat_cum, 1),
                 "Rotation %": round(rot_cum, 1),
                 "Gold ETF (Ayar) %": round(gold_cum_net, 1),
                 "Equal-Weight TSE %": round(tse_cum, 1)})
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv(OUT / "BENCHMARK_COMPARISON.csv", index=False)
    md = ["# مقایسهٔ بنچمارک — Strategy vs Gold ETF (Ayar) vs Equal-Weight TSE", "",
          f"بازه: {YEARS} — استراتژی تحت **شرایط شدید** (هزینه ×۲ + فریز نقدشوندگی).", "",
          md_table(df), "",
          "> Gold ETF = طلای خالص (صندوق عیار/طلای آزاد واقعی). TOTAL طلا پس از",
          "> یک‌بار هزینهٔ رفت‌وبرگشت (‎~۰.۴٪) است. TSE = سبد هم‌وزن ۲۰ سهم بورس تهران.",
          "> اعداد درصد بازده همان بازه هستند."]
    (OUT / "BENCHMARK_COMPARISON.md").write_text("\n".join(md), encoding="utf-8")
    print("  → ذخیره شد: BENCHMARK_COMPARISON.csv / .md")
    return df


def main():
    t0 = time.time()
    data = de.load_all()
    stress = extreme_stress(data)
    bench = benchmark_table(data, stress["extreme_equity"],
                            stress.get("rotation_equity"))

    report = {"date": time.strftime("%Y-%m-%d %H:%M:%S"),
              "years": YEARS, "rebalance_days": REBAL,
              "cost_multiplier_extreme": 2.0,
              "freeze_prob": C.FREEZE_PROB,
              "freeze_extra_days": C.FREEZE_EXTRA_DELAY,
              "baseline": stress["baseline"],
              "cost_x2": stress["cost_x2"],
              "extreme": stress["extreme"],
              "survives": stress["survives"],
              "rotation_baseline": stress["rotation_baseline"],
              "rotation_extreme": stress["rotation_extreme"],
              "rotation_survives": stress["rotation_survives"],
              "benchmark_table": bench.to_dict(orient="records"),
              "runtime_s": round(time.time() - t0, 1)}
    (OUT / "EXTREME_STRESS.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n  گزارش → {OUT / 'EXTREME_STRESS.json'}  ({report['runtime_s']}s)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

