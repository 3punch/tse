"""
main_5m.py — نقطه ورود CLI سیستم ۵-دقیقه‌ای سهمی بورس تهران.
======================================================================
 اجرای نمونا:
   python main_5m.py --mode auto --years 2024 2025 --top-k 5
   python main_5m.py --mode all-in --years 2024 2025
   python main_5m.py --mode top-k --years 2024 2025 --top-k 3
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import config_5m as C
import data_preprocessing as dp
import feature_engineering as fe
import model_training as mt
import backtester as bt
import portfolio_allocator as pa

logger = logging.getLogger("trading_5m.main")


def yearly_breakdown(eq: pd.Series, data: dict, years: list) -> pd.DataFrame:
    """جدول سود/زیان سال‌به‌سال."""
    px = data["px"]
    macro = data["macro"]
    rows = []
    for Y in years:
        seg = eq[eq.index.year == Y]
        if len(seg) < 5:
            continue
        r = seg.pct_change().dropna()
        cum = float(seg.iloc[-1] / seg.iloc[0] - 1) * 100
        sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(252 * 78)) if len(r) > 2 else 0.0
        row = {"year": Y, "strategy_pct": round(cum, 1), "sharpe": round(sh, 2)}
        for a in [C.ASSET_GOLD, C.ASSET_USD]:
            s = macro[a][macro.index.year == Y] if a in macro.columns else pd.Series()
            if len(s) > 2:
                row[f"bh_{a.lower()}_pct"] = round(float(s.iloc[-1] / s.iloc[0] - 1) * 100, 1)
        for a in C.STOCK_SYMBOLS[:3]:  # فقط ۳ سهم้นمونه برای خلاصه
            if a in px.columns:
                s = px[a][px.index.year == Y]
                if len(s) > 2:
                    row[f"bh_{a.lower()}_pct"] = round(float(s.iloc[-1] / s.iloc[0] - 1) * 100, 1)
        rows.append(row)
    return pd.DataFrame(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="سیستم معاملاتی ۵-دقیقه‌ای بورس تهران")
    p.add_argument("--mode", choices=["auto", "all-in", "top-k"], default="auto",
                   help="حالت تخصیص (پیش‌فرض: auto)")
    p.add_argument("--years", type=int, nargs="+", default=C.YEARS,
                   help="سال‌های آزمون (پیش‌فرض: %s)" % C.YEARS)
    p.add_argument("--top-k", type=int, default=C.TOP_K_DEFAULT,
                   help="تعداد سهم در حالت top-k (پیش‌فرض: %d)" % C.TOP_K_DEFAULT)
    p.add_argument("--rebalance-bars", type=int, default=C.REBALANCE_BARS,
                   help="فاصله بازنظیم‌سازی (نوبت ۵دقیقه‌ای)")
    p.add_argument("--use-ml-ranker", action="store_true",
                   help="فعال‌سازی لایه ML Ranker (LightGBM)")
    p.add_argument("--no-risk", action="store_true", help="غیرفعال‌سازی لایه ریسک")
    p.add_argument("--cost-mult", type=float, default=C.COST_MULTIPLIER,
                   help="ضریب هزینه (۱.۰ عادی، ۱.۵ استرس)")
    p.add_argument("--freeze-prob", type=float, default=C.FREEZE_PROB,
                   help="احتمال فریز نقدشوندگی")
    p.add_argument("--out", type=Path, default=C.OUT_DIR, help="پوشedale خروجی")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    years = args.years or C.YEARS
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    # ۱) لود داده
    logger.info("لود دادهٔ ۵-دقیقه‌ای...")
    data = dp.load_all()
    syms = data["meta"]["symbols"]

    # ۲) ویژگی‌سازی
    logger.info("ساخت ویژگی‌ها...")
    X, y, fmeta = fe.build_features(data, syms)

    # ۳) امتیازدهی walk-forward — فاز ۲: Triple Barrier (پیش‌فرض) یا کلاسیک
    logger.info("امتیاز دهی walk-forward (حالت هدف=%s، سنین: %s)...",
                getattr(C, "TARGET_MODE", "forward_return"), years)
    if getattr(C, "TARGET_MODE", "forward_return") == "triple_barrier":
        scores = mt.walkforward_barrier_scores(X, y, syms, test_years=years)
    else:
        scores, regime = mt.walkforward_scores(X, y, syms, test_years=years,
                                                use_ml_ranker=args.use_ml_ranker)

    # احتمالات رژیم walk-forward (آموزش فقط روی داده‌های < Y — causal)
    regime_probs = mt.walkforward_regime_probs(X, test_years=years)
    if regime_probs.empty:
        regime_probs = pd.DataFrame(
            {"p_bear": 0.33, "p_neutral": 0.34, "p_bull": 0.33}, index=scores.index)

    # ۴) بک‌تست
    logger.info("اجرای بک‌تست (حالت=%s, top_k=%d)...", args.mode, args.top_k)
    res = bt.run_backtest(
        data, scores, regime_probs,
        years=years, mode=args.mode, top_k=args.top_k,
        rebalance_bars=args.rebalance_bars,
        use_risk=not args.no_risk,
        cost_multiplier=args.cost_mult,
        freeze_prob=args.freeze_prob)

    # ۵) گزارش
    report = {"mode": args.mode, "years": years,
              "strategy": res["stats"],
              "buy_hold": res["bh_stats"],
              "data_meta": data["meta"],
              "feature_meta": fmeta,
              "runtime_s": round(time.time() - t0, 1)}
    yearly = yearly_breakdown(res["equity"], data, years)
    if not yearly.empty:
        report["yearly"] = yearly.to_dict(orient="records")
        yearly.to_csv(args.out / f"yearly_{args.mode}.csv", index=False)

    (args.out / f"report_{args.mode}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    res["equity"].to_csv(args.out / f"equity_{args.mode}.csv")
    res["weights"].to_csv(args.out / f"weights_{args.mode}.csv")

    print("\n" + "=" * 78)
    print(f"  TSE 5-MIN TRADING SYSTEM — MODE={args.mode}  YEARS={years}")
    print("=" * 78)
    print("  STRATEGY :", res["stats"])
    for a, s in res["bh_stats"].items():
        print(f"  BH {a:<8}:", s)
    if not yearly.empty:
        print("-" * 78)
        print("  YEARLY BREAKDOWN:")
        print(yearly.to_string(index=False))
    print(f"  runtime={report['runtime_s']}s  -> {args.out}")
    print("=" * 78 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())