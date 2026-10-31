"""
main.py — نقطه ورود CLI موتور معاملات چند-دارایی (سهام + طلا + دلار).
======================================================================
جریان:
  1. بارگذاری داده چند-دارایی (data_engine).
  2. اجرای بک‌تست walk-forward در سه حالت:
       • regime   — فقط تخصیص مبتنی بر رژیم/مومنتوم (هستهٔ مالی)
       • ml       — فقط ensemble یادگیری ماشین
       • blend    — ترکیب ML + RL + رژیم (پیش‌فرض، با RL)
       • blend_norl — ترکیب ML + رژیم (بدون RL، سریع‌تر)
  3. مقایسه با buy-and-hold هر دارایی و ذخیرهٔ گزارش + نمودار.

اجرا:
  python main.py --mode blend --years 2022 2023 2024 2025
  python main.py --mode regime            # سریع، فقط رژیم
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

import config as C
import data_engine as de
from backtester import run_backtest, perf_stats
from allocator import regime_tilt, normalize_weights
from rotation_backtest import run_rotation_only

logger = logging.getLogger("trading.main")


def yearly_breakdown(res: dict, data: dict, years: list) -> pd.DataFrame:
    """جدول سود/زیان سال‌به‌سال استراتژی در برابر بنچمارک‌ها."""
    eq = res["equity"]
    px = data["px"]
    rows = []
    for Y in years:
        seg = eq[eq.index.year == Y]
        if len(seg) < 5:
            continue
        r = seg.pct_change().dropna()
        cum = float(seg.iloc[-1] / seg.iloc[0] - 1) * 100
        sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(252)) if len(r) > 2 else 0.0
        row = {"year": Y, "strategy_pct": round(cum, 1), "sharpe": round(sh, 2)}
        for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
            s = px[a][px.index.year == Y]
            if len(s) > 2:
                row[f"bh_{a.lower()}_pct"] = round(
                    float(s.iloc[-1] / s.iloc[0] - 1) * 100, 1)
        rows.append(row)
    return pd.DataFrame(rows)


def run_momentum_only(data: dict, years: list,
                      rebalance: int = 20, use_risk: bool = True,
                      execution_delay: int = C.EXECUTION_DELAY,
                      cost_multiplier: float = C.COST_MULTIPLIER,
                      freeze_prob: float = 0.0,
                      freeze_extra_delay: int = 0) -> dict:
    """بک‌تست momentum بلندمدت با rebalance دوره‌ای — نسخهٔ ضد-لو‌ره.

    تأخیر اجرا (execution delay) — دو‌مرحله‌ای و صحیح:
      مرحلهٔ ۱ (سیگنال): در روز T با close روز T، وزن هدف w_T محاسبه می‌شود
        (momentum از بازده‌های ≤ T-1 → کاملاً causal).
      مرحلهٔ ۲ (اجرا): وزن w_T در **open روز T+1** روی سبد اعمال می‌شود و
        بازده روز T+1 را کسب می‌کند. یعنی سیگنال روز T → بازده روز T+1.
        این خوش‌بینی «اجرا در close روز T و گرفتن بازده همان روز» را حذف می‌کند.
        اگر execution_delay=0 شود، سیگنال T بلافاصله بازده T را می‌گیرد
        (رفتار خوش‌بینانهٔ قدیمی، فقط برای مقایسه).

    فریز نقدشوندگی (liquidity freeze):
      اگر freeze_prob>0، هر بازتنظیم با آن احتمال دچار تأخیر اضافی
      (freeze_extra_days روز) می‌شود؛ در آن بازه وزن قبلی حفظ می‌گردد
      (سیگنال جدید دیرتر اجرا می‌شود). مدل بدترین‌حالت نقدشوندگی بورس.

    هزینه‌ها (در روز اجرا):
      • کارمزد+اسلیپج روی تغییر وزن (ضربدر cost_multiplier).
      • gap penalty شبانه (close T → open T+1) هنگام ورود/خروج واقعی.
    """
    from allocator import momentum_weights
    from risk import RiskOverlay
    px, rets = data["px"], data["rets"]
    assets = [a for a in C.ASSETS if a in px.columns]
    test_idx = px.index[px.index.year.isin(years)]
    rng = np.random.default_rng(C.RANDOM_SEED)

    # ---- مرحلهٔ ۱: وزن هدف causal برای هر روز (فقط از گذشته) ----
    target_w = {}                     # روز -> وزن هدف مبتنی بر close همان روز
    cur_w = {a: 1.0 / len(assets) for a in assets}
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        if i % rebalance == 0 or (i > 0 and dt.year != test_idx[i - 1].year):
            cur_w = momentum_weights(hist) if len(hist) > 60 else \
                normalize_weights({a: 1.0 / len(assets) for a in assets})
        target_w[dt] = dict(cur_w)

    # ---- تعیین تأخیر اجرای هر بازتنظیم (rebalance) با فریز احتمالی ----
    # برای هر بازتنظیم i، تأخیر مؤثر = execution_delay (+freeze_extra_days
    # با احتمال freeze_prob). سپس «تاریخ اجرای واقعی» هر بازتنظیم ساخته
    # می‌شود و منحنی وزن سبد از آخرین بازتنظیمِ اجراشده می‌آید.
    rebal_events = []   # (idx_اجرا, dt_سیگنال)
    for i, dt in enumerate(test_idx):
        is_rebal = (i % rebalance == 0 or
                    (i > 0 and dt.year != test_idx[i - 1].year))
        if is_rebal:
            frozen = freeze_prob > 0 and rng.random() < freeze_prob
            eff = execution_delay + (freeze_extra_delay if frozen else 0)
            j = i + eff
            if j < len(test_idx):
                rebal_events.append((j, dt))
    # نگاشت روز-اجرا -> dt-سیگنالِ همان روز (آخرین بازتنظیمی که در آن روز اجرا شده)
    exec_map = {}
    for j, dt in rebal_events:
        exec_map[j] = dt

    # ---- مرحلهٔ ۲: اجرا با تأخیر + هزینه روی روز اجرا ----
    risk = RiskOverlay() if use_risk else None
    eq = [1.0]
    eq_idx = [test_idx[0]]
    w_prev_raw = None          # آخرین وزن «هدف» اجراشده (پیش از vol-scale)
    total_cost = 0.0
    port_rets = []
    weight_rows = []
    active_sig = test_idx[0]   # آخرین سیگنالِ فعال روی سبد
    for k in range(execution_delay, len(test_idx)):
        exec_dt = test_idx[k]
        if k in exec_map:
            active_sig = exec_map[k]         # یک بازتنظیم امروز اجرا شد
        sig_dt = active_sig
        w_raw = dict(target_w[sig_dt])       # وزن هدف (برای محاسبهٔ هزینه)
        w = dict(w_raw)
        # لایه ریسک با داده تا *قبل* از روز اجرا (causal)
        if risk is not None:
            pr = pd.Series(port_rets[-25:])
            w, _ = risk.apply(w, pr, equity_now=eq[-1])
        # هزینه فقط روی تغییر وزن «هدف» (نه تغییرات ریز روزانهٔ vol-scale)
        if w_prev_raw is None:
            change = {a: w_raw[a] for a in assets}   # ورود اولیه
        else:
            change = {a: abs(w_raw[a] - w_prev_raw[a]) for a in assets}
        traded = sum(change.values()) > 0.02
        day_cost = sum((c if c > 0.02 else 0.0) * cost_multiplier *
                       (C.FEES_PER_SIDE[a] + C.SLIPPAGE_PER_SIDE[a])
                       for a, c in change.items())
        gap = (sum(w[a] * cost_multiplier * C.GAP_PENALTY[a]
                   for a in assets if a != C.ASSET_CASH)
               if traded else 0.0)
        total_cost += day_cost + gap
        r_day = rets.loc[exec_dt]
        gross = sum(w[a] * (0.0 if a == C.ASSET_CASH else r_day.get(a, 0.0))
                    for a in assets)
        new_eq = eq[-1] * (1.0 + gross - day_cost - gap)
        port_rets.append((new_eq / eq[-1]) - 1.0)
        eq.append(new_eq)
        eq_idx.append(exec_dt)
        w_prev_raw = w_raw
        weight_rows.append({"date": exec_dt, **w})

    equity = pd.Series([1.0] + eq[1:], index=pd.DatetimeIndex(eq_idx))
    equity = equity[~equity.index.duplicated(keep="first")].sort_index()
    weights_df = pd.DataFrame(weight_rows)
    if not weights_df.empty:
        weights_df = weights_df.set_index("date")
    stats = perf_stats(equity)
    stats.update({"total_cost_pct": round(total_cost * 100, 2),
                  "n_days": int(len(eq_idx) - 1), "use_rl": False,
                  "execution_delay": execution_delay,
                  "cost_multiplier": cost_multiplier})
    bh_curves, bh = {}, {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a].reindex(test_idx).ffill()
        bh_curves[a] = pd.Series((s / s.iloc[0]).values, index=test_idx)
        bh[a] = perf_stats(bh_curves[a])
    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh, "bh_curves": bh_curves}


def run_regime_only(data: dict, years: list) -> dict:
    """بک‌تست فقط با لایه رژیم/مومنتوم (بدون ML/RL) — سریع و پایه."""
    px, rets = data["px"], data["rets"]
    assets = [a for a in C.ASSETS if a in px.columns]
    test_idx = px.index[px.index.year.isin(years)]
    eq, eq_idx = [1.0], [test_idx[0]]
    w_prev = {a: 1.0 / len(assets) for a in assets}
    total_cost = 0.0
    weight_rows = []
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        w = regime_tilt(px.loc[dt], hist) if len(hist) > 60 else \
            normalize_weights({a: 1.0 / len(assets) for a in assets})
        day_cost = sum(abs(w[a] - w_prev[a]) * (C.FEES_PER_SIDE[a] +
                       C.SLIPPAGE_PER_SIDE[a]) for a in assets)
        total_cost += day_cost
        r_day = rets.loc[dt]
        gross = sum(w[a] * (0.0 if a == C.ASSET_CASH else r_day.get(a, 0.0))
                    for a in assets)
        eq.append(eq[-1] * (1.0 + gross - day_cost))
        eq_idx.append(dt)
        w_prev = w
        weight_rows.append(w)
    equity = pd.Series(eq, index=pd.DatetimeIndex(eq_idx))
    weights_df = pd.DataFrame(weight_rows, index=test_idx)
    stats = perf_stats(equity)
    stats.update({"total_cost_pct": round(total_cost * 100, 2),
                  "n_days": int(len(test_idx)), "use_rl": False})
    bh_curves, bh = {}, {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a].reindex(test_idx).ffill()
        bh_curves[a] = pd.Series((s / s.iloc[0]).values, index=test_idx)
        bh[a] = perf_stats(bh_curves[a])
    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh, "bh_curves": bh_curves}


def plot_results(res: dict, path: Path, title: str):
    """رسم منحنی equity استراتژی در برابر بنچمارک‌های buy-and-hold."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(11, 6))
    (res["equity"] / res["equity"].iloc[0]).plot(ax=ax, lw=2.4,
                                                 label="STRATEGY", color="#0b7")
    colors = {"TSE": "#e74c3c", "GOLD": "#f39c12", "USD": "#27ae60"}
    for a, curve in res.get("bh_curves", {}).items():
        (curve / curve.iloc[0]).plot(ax=ax, lw=1.4, alpha=0.85,
                                     label=f"BH {a}", color=colors.get(a),
                                     linestyle="--")
    ax.set_title(title, fontsize=13, fontweight="bold")
    ax.set_ylabel("Cumulative return (base = 1)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Multi-asset Iran trading engine")
    p.add_argument("--mode", default="momentum",
                   choices=["momentum", "regime", "ml", "blend", "blend_norl",
                            "rotation"])
    p.add_argument("--years", type=int, nargs="+", default=None)
    p.add_argument("--rebalance", type=int, default=C.REBALANCE_DAYS,
                   help="فاصلهٔ بازتنظیم وزن (روز) در حالت momentum")
    p.add_argument("--no-risk", action="store_true",
                   help="غیرفعال کردن لایه مدیریت ریسک (vol-target + dd-guard)")
    p.add_argument("--use-ml", action="store_true",
                   help="در حالت rotation، لایه ML را هم فعال کن (کندتر)")
    p.add_argument("--no-gold-switch", action="store_true",
                   help="در حالت rotation، سوییچ TSE→طلا در Risk-Off غیرفعال شود")
    p.add_argument("--out", type=Path, default=C.OUT_DIR)
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    years = args.years or C.YEARS
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    data = de.load_all()
    if args.mode == "momentum":
        res = run_momentum_only(data, years, rebalance=args.rebalance,
                                use_risk=not args.no_risk)
    elif args.mode == "rotation":
        # Multi-Asset Rotation: سوییچ TSE↔طلا در Risk-Off (MA200 + DD-guard)
        res = run_rotation_only(
            data, years, rebalance=args.rebalance,
            use_risk=not args.no_risk,
            use_ml=args.use_ml,
            use_gold_switch=not args.no_gold_switch)
    elif args.mode == "regime":
        res = run_regime_only(data, years)
    elif args.mode == "blend_norl":
        res = run_backtest(data, years=years, use_rl=False,
                           use_risk=not args.no_risk,
                           rebalance_days=args.rebalance)
    elif args.mode == "blend":
        res = run_backtest(data, years=years, use_rl=True,
                           use_risk=not args.no_risk,
                           rebalance_days=args.rebalance)
    elif args.mode == "ml":
        # فقط ML: رژیم را خنثی کن با وزن صفر
        orig = (C.W_ML, C.W_REGIME)
        C.W_ML, C.W_REGIME = 1.0, 0.0
        res = run_backtest(data, years=years, use_rl=False,
                           use_risk=not args.no_risk,
                           rebalance_days=args.rebalance)
        C.W_ML, C.W_REGIME = orig

    report = {"mode": args.mode, "years": years,
              "strategy": res["stats"],
              "buy_hold": {k: v for k, v in res["bh_stats"].items()},
              "data_meta": data["meta"],
              "runtime_s": round(time.time() - t0, 1)}
    yearly = yearly_breakdown(res, data, years)
    if not yearly.empty:
        report["yearly"] = yearly.to_dict(orient="records")
        yearly.to_csv(args.out / f"yearly_{args.mode}.csv", index=False)
    (args.out / f"report_{args.mode}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    res["equity"].to_csv(args.out / f"equity_{args.mode}.csv")
    res["weights"].to_csv(args.out / f"weights_{args.mode}.csv")
    plot_results(res, args.out / f"equity_{args.mode}.png",
                 f"Multi-asset strategy ({args.mode}) — {years}")

    print("\n" + "=" * 78)
    print(f"  MULTI-ASSET TRADING ENGINE — MODE={args.mode}  YEARS={years}")
    print("=" * 78)
    print("  STRATEGY :", res["stats"])
    for a, s in res["bh_stats"].items():
        print(f"  BH {a:<5}:", s)
    if not yearly.empty:
        print("-" * 78)
        print("  YEARLY BREAKDOWN:")
        print(yearly.to_string(index=False))
    print(f"  runtime={report['runtime_s']}s  -> {args.out}")
    print("=" * 78 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
