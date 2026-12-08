"""
sweep_5m.py — Grid Search / بهینه‌سازی سیستم ۵-دقیقه‌ای (ضد Overfitting).
=======================================================================
سه مرحله walk-forward:
  مرحلهٔ A — وزن‌های skor ترکیبی روی سال‌های «انتخاب» (پیش‌فرض 2022–2023)
  مرحلهٔ B — پارامتر‌های allocator (rebalance_bars × threshold) با بهترین وزن‌ها
  مرحلهٔ C — اعتبارسنجی بهترین پیکربندی‌ها روی سال‌های hold-out (2024–2025)

انتخاب نهایی بر اساس Sharpe مرحلهٔ C (سال‌های دیده‌نشده) تا از overfitting
به سال‌های انتخاب جلوگیری شود.

مثال:
  python sweep_5m.py            # گرید کامل (~17 بک‌تست)
  python sweep_5m.py --quick    # گرید کوچک (~6 بک‌تست)
  python sweep_5m.py --top 5 --no-risk
"""
from __future__ import annotations

import argparse
import itertools
import json
import logging
import time
from pathlib import Path
from typing import Dict, List, Tuple, Optional

import numpy as np
import pandas as pd

import config_5m as C
import data_preprocessing as dp
import feature_engineering as fe
import model_training as mt
import backtester as bt

logger = logging.getLogger("trading_5m.sweep")

# ---------------------------------------------------------------------------
# شبکهٔ جستجو
# ---------------------------------------------------------------------------
# (w_mom, w_sent, w_rel, w_vol, w_limit)
WEIGHT_GRID: List[Tuple[float, float, float, float, float]] = [
    (0.40, 0.25, 0.20, 0.10, 0.30),  # baseline
    (0.60, 0.15, 0.20, 0.10, 0.30),  # momentum-heavy
    (0.25, 0.45, 0.25, 0.10, 0.30),  # sentiment-heavy
    (0.30, 0.20, 0.40, 0.10, 0.30),  # rel-strength-heavy
    (0.45, 0.20, 0.20, 0.20, 0.30),  # risk-aware (جریمهٔ نوسان ↑)
    (0.35, 0.25, 0.25, 0.10, 0.10),  # جریمهٔ قیمت‌محدود ↓
]
REBAL_GRID: List[int] = [96, 192]
THRESH_GRID: List[float] = [0.0, 0.10]
SENS_GRID: List[float] = [0.35, 0.50]   # فاز ۲: حساسیت ریسک-آف (سهم سهام در رژیم نزولی)

def build_context(years: List[int]):
    """
    لود داده، ویژگی‌سازی و احتمالات رژیم — فقط یک بار (گران‌ترین بخش).
    برای همهٔ کامبو‌های sweep مشترک است.
    """
    data = dp.load_all()
    syms = data["meta"]["symbols"]
    X, y, fmeta = fe.build_features(data, syms)
    regime_probs = mt.walkforward_regime_probs(X, test_years=years)
    # فاز ۲: امتیاز Triple Barrier فقط یک بار (مستقل از پارامتر‌های sweep)
    scores_base = None
    if getattr(C, "TARGET_MODE", "forward_return") == "triple_barrier":
        scores_base = mt.walkforward_barrier_scores(X, y, syms, test_years=years)
    return data, syms, X, y, regime_probs, fmeta, scores_base


def eval_config(data, syms, X, y, regime_probs,
                years: List[int],
                score_weights: Tuple[float, ...] = None,
                rebalance_bars: int = C.REBALANCE_BARS,
                rebalance_threshold: float = C.REBALANCE_THRESHOLD,
                mode: str = "auto",
                top_k: int = C.TOP_K_DEFAULT,
                use_risk: bool = True,
                switch_gap: float = C.SWITCH_SCORE_GAP,
                stage: str = "",
                verbose: bool = False,
                scores_base: "pd.DataFrame | None" = None,
                risk_off_sensitivity: float | None = None) -> Dict:
    """
    ارزیابی یک پیکربندی روی سال‌های داده‌شده (walk-forward؛ مدل/رژیم از قبل fit شده).
    فاز ۲: اگر scores_base (امتیاز Triple Barrier) داده شود از آن استفاده می‌شود؛
    وگرنه skor ترکیبی کلاسیک + مدولاسیون رژیم.
    خروجی: dict آماری برای جدول نتایج.
    """
    if scores_base is not None:
        scores = scores_base
    else:
        scores = mt.composite_stock_score(X, y, syms, lookback=60,
                                          weights=score_weights)
        scores = mt.apply_regime_modulation(scores, regime_probs)
    # محدود کردن ردیف‌ها به سال‌های همین ارزیابی (سرعت)
    scores = scores[scores.index.year.isin(years)]

    res = bt.run_backtest(data, scores, regime_probs,
                          years=years, mode=mode, top_k=top_k,
                          rebalance_bars=rebalance_bars,
                          rebalance_threshold=rebalance_threshold,
                          switch_gap=switch_gap, use_risk=use_risk,
                          risk_off_sensitivity=risk_off_sensitivity)
    s = res["stats"]
    out = {
        "stage": stage,
        "weights": tuple(score_weights) if score_weights is not None else None,
        "risk_off_sensitivity": (C.RISK_OFF_SENSITIVITY
                                 if risk_off_sensitivity is None
                                 else risk_off_sensitivity),
        "rebalance_bars": rebalance_bars,
        "rebalance_threshold": rebalance_threshold,
        "mode": mode,
        "top_k": top_k,
        "use_risk": use_risk,
        "sharpe": s.get("sharpe", 0.0),
        "sortino": s.get("sortino", 0.0),
        # فاز ۲ — معیار انتخاب: بازده ریسک-تعدیل‌شده (میانگین Sharpe و Sortino)
        "radj": round(0.5 * s.get("sharpe", 0.0) + 0.5 * s.get("sortino", 0.0), 3),
        "cum_pct": s.get("cum_pct", 0.0),
        "maxdd_pct": s.get("maxdd_pct", 0.0),
        "calmar": s.get("calmar", 0.0),
        "cost_pct": s.get("total_cost_pct", 0.0),
        "n_rebalances": s.get("n_rebalances", 0),
        "n_stop_events": s.get("n_stop_events", 0),
        "bh_gold_cum_pct": res["bh_stats"].get(C.ASSET_GOLD, {}).get("cum_pct"),
        "years": tuple(years),
    }
    if verbose:
        logger.info("[%s] w=%s topk=%d rb=%d th=%.2f → radj=%.3f sh=%.3f cum=%.1f%% "
                    "dd=%.1f%% cost=%.1f%%",
                    stage, score_weights, top_k, rebalance_bars, rebalance_threshold,
                    out["radj"], out["sharpe"], out["cum_pct"],
                    out["maxdd_pct"], out["cost_pct"])
    return out


def _rank(rows: List[Dict], key: str = "radj") -> List[Dict]:
    """
    مرتب‌سازی نزولی بر اساس بازدهٔ ریسک-تعدیل‌شده radj = میانگین(Sharpe, Sortino)
    (فاز ۲: به‌جای بازده تجمعی خام — جلوگیری از تعقیب بازده با ریسک بالا)؛
    تساوی → کمترین هزینه.
    """
    return sorted(rows, key=lambda r: (-r.get(key, -9e9),
                                       r.get("cost_pct", 9e9)))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Sweep پارامتر‌های سیستم ۵-دقیقه‌ای")
    p.add_argument("--train-years", type=int, nargs="+", default=[2023],
                   help="سال‌های انتخاب (مرحلهٔ A/B). پیش‌فرض [2023]: دادهٔ مشترک "
                        "۲۰ سهم از ۲۰۲۱-۰۷ شروع می‌شود و walk-forward برای ۲۰۲۲ "
                        "دادهٔ آموزشی کافی ندارد")
    p.add_argument("--valid-years", type=int, nargs="+", default=[2024, 2025],
                   help="سال‌های hold-out (مرحلهٔ C)")
    p.add_argument("--top", type=int, default=3,
                   help="تعداد پیکربندی برتر برای اعتبارسنجی")
    p.add_argument("--quick", action="store_true", help="گرید کوچک‌تر")
    p.add_argument("--mode", choices=["auto", "all-in", "top-k"], default="auto")
    p.add_argument("--top-k", type=int, default=C.TOP_K_DEFAULT)
    p.add_argument("--no-risk", action="store_true")
    p.add_argument("--out", type=Path, default=C.OUT_DIR)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M%S")
    args.out.mkdir(parents=True, exist_ok=True)

    weight_grid = WEIGHT_GRID[:2] if args.quick else WEIGHT_GRID
    rebal_grid = [C.REBALANCE_BARS] if args.quick else REBAL_GRID
    thresh_grid = [C.REBALANCE_THRESHOLD] if args.quick else THRESH_GRID
    sens_grid = [None] if args.quick else SENS_GRID

    all_years = list(dict.fromkeys(list(args.train_years) + list(args.valid_years)))
    t0 = time.time()
    logger.info("ساخت context (داده+ویژگی+رژیم+امتیاز barrier) برای سال‌های %s ...", all_years)
    data, syms, X, y, regime_probs, _, scores_base = build_context(all_years)
    logger.info("context آماده شد (%.0fs)", time.time() - t0)

    common = dict(mode=args.mode, use_risk=not args.no_risk)

    # ---- مرحلهٔ A: پارامتر‌های امتیاز روی سال‌های انتخاب ----
    # فاز ۲ (barrier): grid وزن skor جایگزین می‌شود با grid تعداد سهم برتر (top_k)
    stage_a: List[Dict] = []
    if scores_base is not None:
        topk_grid = [C.TOP_K_DEFAULT] if args.quick else [1, 3, 5]
        grid_a = [({"score_weights": None, "top_k": k}, f"topk={k}")
                  for k in topk_grid]
    else:
        grid_a = [({"score_weights": w, "top_k": args.top_k}, str(w))
                  for w in weight_grid]
    logger.info("مرحلهٔ A: %d پیکربندی × سال‌های %s", len(grid_a), args.train_years)
    for extra, _label in grid_a:
        r = eval_config(data, syms, X, y, regime_probs,
                        years=list(args.train_years),
                        rebalance_bars=C.REBALANCE_BARS,
                        rebalance_threshold=C.REBALANCE_THRESHOLD,
                        stage="A", verbose=True, scores_base=scores_base,
                        **common, **extra)
        stage_a.append(r)
    stage_a = _rank(stage_a)
    n_keep_b = 1 if args.quick else 2
    best_params = [{"score_weights": r["weights"], "top_k": r["top_k"]}
                   for r in stage_a[:n_keep_b]]

    # ---- مرحلهٔ B: پارامتر‌های allocator (rb × threshold × حساسیت ریسک-آف) ----
    stage_b: List[Dict] = []
    combos = list(itertools.product(rebal_grid, thresh_grid, sens_grid))
    logger.info("مرحلهٔ B: %d پیکربندی × %d کامبو = %d بک‌تست",
                len(best_params), len(combos), len(best_params) * len(combos))
    for prm in best_params:
        for rb, th, rs in combos:
            r = eval_config(data, syms, X, y, regime_probs,
                            years=list(args.train_years),
                            rebalance_bars=rb, rebalance_threshold=th,
                            stage="B", verbose=True, scores_base=scores_base,
                            risk_off_sensitivity=rs,
                            **common, **prm)
            stage_b.append(r)

    # ---- مرحلهٔ C: اعتبارسنجی بهترین‌ها روی سال‌های hold-out ----
    seen, candidates = set(), []
    for r in _rank(stage_a + stage_b):
        key = (r["weights"], r["top_k"], r["rebalance_bars"],
               r["rebalance_threshold"], r["risk_off_sensitivity"])
        if key not in seen:
            seen.add(key)
            candidates.append(r)
    stage_c: List[Dict] = []
    logger.info("مرحلهٔ C: %d پیکربندی برتر روی سال‌های %s",
                min(args.top, len(candidates)), args.valid_years)
    for r in candidates[:args.top]:
        rc = eval_config(data, syms, X, y, regime_probs,
                         years=list(args.valid_years),
                         rebalance_bars=r["rebalance_bars"],
                         rebalance_threshold=r["rebalance_threshold"],
                         risk_off_sensitivity=r["risk_off_sensitivity"],
                         stage="C", verbose=True, scores_base=scores_base,
                         **common,
                         score_weights=r["weights"], top_k=r["top_k"])
        stage_c.append(rc)
    stage_c = _rank(stage_c)

    # ---- ذخیره و گزارش ----
    rows = stage_a + stage_b + stage_c
    df = pd.DataFrame(rows)
    df.to_csv(args.out / "sweep_results.csv", index=False)
    if stage_c:
        (args.out / "sweep_best.json").write_text(
            json.dumps(stage_c[0], indent=2, ensure_ascii=False, default=str),
            encoding="utf-8")

    print("\n" + "=" * 100)
    print("  SWEEP RESULTS — مرحلهٔ C (اعتبارسنجی hold-out: %s)" % (args.valid_years,))
    print("=" * 100)
    if stage_c:
        cols = ["top_k", "risk_off_sensitivity", "rebalance_bars",
                "rebalance_threshold", "sharpe",
                "sortino", "radj", "cum_pct", "maxdd_pct", "cost_pct",
                "bh_gold_cum_pct", "n_rebalances"]
        print(pd.DataFrame(stage_c)[cols].to_string(index=False))
    print("-" * 100)
    print("  نتایج کل در:", args.out / "sweep_results.csv")
    print("  runtime=%.0fs" % (time.time() - t0))
    print("=" * 100 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



# ---CHUNK-END---
