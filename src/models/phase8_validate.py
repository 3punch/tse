"""
phase8_validate.py
------------------
Phase 8: out-of-sample validation of the Phase-7 adaptive swing strategy on a
MULTI-YEAR dataset, with TSE microstructure features, and USD / Gold adjusted
returns.

NO TEST-SET SELECTION
---------------------
1. Model hyper-parameters are tuned with a random search scored ONLY on VALID
   (`phase5.tune_lightgbm` / `tune_xgboost` receive the validation slice).
2. The probability THRESHOLD and the exit CONFIG are chosen by running the full
   event-driven backtest on VALID and maximising `return - |max drawdown|`.
3. The single selected (config, threshold) is then executed ONCE on TEST
   (calendar 2025). TEST is never inspected while choosing anything.

USD / GOLD ADJUSTMENT - READ THIS
--------------------------------
The USD/IRT and Iranian gold DAILY HISTORY could not be obtained from any free,
unauthenticated source during this run (TGJU exposes current quotes only, every
history route returns HTTP 404, and Navasan requires an API key). Rather than
invent a rate series, `load_fx()` reads a CSV at `--fx` with the schema

    date,usd_irt,gold_irt
    2025-01-01,<rial per USD>,<rial per gram of 18k gold>

and the module reports the USD-adjusted block ONLY when that file exists.
Without it the USD-adjusted line is emitted as BLOCKED and a clearly-labelled
devaluation SENSITIVITY band is printed instead (illustrative, not a measurement).

Usage:
    python src/models/phase8_validate.py
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = REPO_ROOT / "src" / "models"
DATA_DIR = REPO_ROOT / "src" / "data_processing"
for _p in (str(MODELS_DIR), str(DATA_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import phase5_benchmark_1h as p5  # noqa: E402
import phase6_daily_strategy as p6  # noqa: E402
import phase7_swing_strategy as p7  # noqa: E402
import phase8_dataset as p8d  # noqa: E402

logger = logging.getLogger("phase8")

DATASET = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"
OUTDIR = REPO_ROOT / ".cache" / "phase8"
DEFAULT_FX = REPO_ROOT / ".cache" / "phase8" / "fx_rates.csv"

# Labels the three-timeframe reference points from Phase 6 / Phase 7.
PHASE6_BASELINE_PCT = 19.761
PHASE7_BASELINE_PCT = 26.411


# ---------------------------------------------------------------------------
# FX / gold
# ---------------------------------------------------------------------------
def load_fx(path: Path) -> Optional[pd.DataFrame]:
    """Load a daily `date,usd_irt,gold_irt` CSV. Returns None when unavailable."""
    p = Path(path)
    if not p.exists():
        logger.warning("FX file %s not found -> USD-adjusted block is BLOCKED", p)
        return None
    df = pd.read_csv(p)
    df.columns = [c.strip().lower() for c in df.columns]
    if not {"date", "usd_irt"} <= set(df.columns):
        logger.warning("FX file missing required columns date,usd_irt")
        return None
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    if "gold_irt" not in df.columns:
        df["gold_irt"] = np.nan
    logger.info("FX loaded: %d rows %s .. %s", len(df), df["date"].min().date(),
                df["date"].max().date())
    return df.sort_values("date").reset_index(drop=True)


def fx_at(fx: Optional[pd.DataFrame], when: pd.Timestamp, col: str = "usd_irt"):
    """Last observation at or before `when`."""
    if fx is None or col not in fx or fx[col].isna().all():
        return None
    s = fx.loc[fx["date"] <= when, col].dropna()
    return float(s.iloc[-1]) if len(s) else None


def usd_adjusted(irt_return_pct: float, fx_start: float, fx_end: float) -> float:
    """Convert an IRT holding-period return into USD.

    fx is quoted as IRIA per USD, so devaluation is fx_end/fx_start - 1 and
        (1 + r_irt) / (1 + devaluation) - 1  ==  (1 + r_irt) * fx_start/fx_end - 1
    """
    if not fx_start or not fx_end or fx_start <= 0:
        return float("nan")
    return 100.0 * ((1.0 + irt_return_pct / 100.0) * (fx_start / fx_end) - 1.0)

# ---------------------------------------------------------------------------
# Backtest helpers
# ---------------------------------------------------------------------------
def build_signal_map(bars: pd.DataFrame, p_up: np.ndarray, threshold: float) -> Dict:
    """Signal map for every bar (entries AND exits read it)."""
    out = {}
    for (_, r), pu in zip(bars.iterrows(), p_up):
        prox = float(r["dist_to_swing_high_pct"])
        out[(str(r["Symbol"]), r["DateTime"])] = {
            "p_up": float(pu), "threshold": float(threshold),
            "atr_pct": float(r["atr_pct"]),
            "valley_score": float(r["valley_score"]),
            "peak_score": float(r["peak_score"]),
            "dist_to_swing_high_pct": prox if np.isfinite(prox) else np.nan,
        }
    return out


def run_backtest(bars, p_up, threshold, cfg, args):
    """Execute the Phase-7 adaptive engine on one bar slice."""
    signals = build_signal_map(bars, p_up, threshold)
    engine = p7.AdaptiveExitEngine(**cfg)
    trades, curve = engine.run(bars, signals)
    perf = p7.performance_metrics(trades, curve, args.initial_equity)
    return trades, curve, perf


def selection_score(perf: Dict[str, Any]) -> float:
    """Validation objective: return penalised by drawdown (higher is better)."""
    return perf["cumulative_return_pct"] - abs(perf["max_drawdown_pct"])


def select_on_validation(bars, p_up, configs, thresholds, args):
    """Pick (config, threshold) using ONLY the validation slice."""
    rows = []
    for cname, cfg in configs.items():
        for thr in thresholds:
            trades, curve, perf = run_backtest(bars, p_up, thr, cfg, args)
            rows.append({"config": cname, "threshold": thr,
                         "selection_score": round(selection_score(perf), 4),
                         "cumulative_return_pct": perf["cumulative_return_pct"],
                         "win_rate_pct": perf["win_rate_pct"],
                         "profit_factor": perf["profit_factor"],
                         "avg_holding_days": perf["avg_holding_days"],
                         "max_drawdown_pct": perf["max_drawdown_pct"],
                         "num_trades": perf["num_trades"]})
            logger.info("[VALID] %-22s thr=%.2f score=%+7.3f ret=%+7.3f%% dd=%6.2f%%",
                        cname, thr, rows[-1]["selection_score"],
                        rows[-1]["cumulative_return_pct"],
                        rows[-1]["max_drawdown_pct"])
    if not rows:
        raise RuntimeError("no validation candidates produced trades")
    df = pd.DataFrame(rows)
    best = df.loc[df["selection_score"].idxmax()]
    logger.info("[VALID] SELECTED %s @ thr=%.2f (score %+.3f)", best["config"],
                best["threshold"], best["selection_score"])
    return df, best


# ---------------------------------------------------------------------------
# Feature assembly
# ---------------------------------------------------------------------------
def build_features(args) -> pd.DataFrame:
    """Load the dataset, add Phase-7 swing features, apply the split."""
    df = pd.read_parquet(args.dataset)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    df = p7.add_swing_features(df, zz_pct=args.zz_pct, pivot_w=args.pivot_w,
                               atr_w=args.atr_w, sq_win=args.sq_win)
    swing = [c for c in p7.SWING_FEATURES]
    micro = list(p8d.MICRO_FEATURES) if not args.no_micro else []
    micro = [c for c in micro if c in df.columns]
    for c in swing + micro:
        df[c] = pd.to_numeric(df[c], errors="coerce").replace(
            [np.inf, -np.inf], np.nan).fillna(0.0)
    feats = list(p5.TECH) + swing + micro
    if args.with_news:
        news = [c for c in p5.NEWS if c in df.columns]
        for c in news:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        feats = feats + news
    df = df.dropna(subset=["target_return", "target_direction"]).reset_index(drop=True)
    tr, va, te = p8d.split_frame(df)
    for name, d in (("train", tr), ("valid", va), ("test", te)):
        logger.info("[split] %-5s %7d rows | %4d sessions | %s .. %s", name,
                    len(d), d["DateTime"].nunique(), d["DateTime"].min().date(),
                    d["DateTime"].max().date())
    return df, feats, tr, va, te

def buy_and_hold(feat: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp,
                 fee_pct: float) -> Dict[str, Any]:
    """Equal-weight buy & hold across all tickers between two dates.

    Net of the same 1.25 % round-trip fee the strategy pays, so the comparison
    is like-for-like. `feat` must contain Close and DateTime.
    """
    d = feat[(feat["DateTime"] >= start) & (feat["DateTime"] <= end)]
    if d.empty:
        return {}
    per = []
    for _, g in d.groupby("Symbol"):
        g = g.sort_values("DateTime")
        if len(g) < 2 or g["Close"].iloc[0] <= 0:
            continue
        per.append(g["Close"].iloc[-1] / g["Close"].iloc[0] - 1.0)
    if not per:
        return {}
    per = np.array(per)
    ew = float(per.mean())
    return {"start": str(start.date()), "end": str(end.date()),
            "symbols": len(per),
            "gross_equal_weight_pct": round(100.0 * ew, 3),
            "net_of_fees_pct": round(100.0 * ew - 200.0 * fee_pct, 3),
            "median_symbol_pct": round(100.0 * float(np.median(per)), 3),
            "best_symbol_pct": round(100.0 * float(per.max()), 3),
            "worst_symbol_pct": round(100.0 * float(per.min()), 3)}


def run(args) -> Dict[str, Any]:
    t0 = time.time()
    df, feats, tr, va, te = build_features(args)
    logger.info("Feature set: %d (%d tech + %d swing + %d microstructure)",
                len(feats), len(p5.TECH), len(p7.SWING_FEATURES),
                len(p8d.MICRO_FEATURES) if not args.no_micro else 0)

    X = df[feats].to_numpy(dtype=np.float32)
    y_r = df["target_return"].to_numpy(dtype=np.float32)
    y_c = df["target_direction"].to_numpy(dtype=np.float32)
    Xtr, Xva, Xte = X[tr.index], X[va.index], X[te.index]
    ytr_r, ytr_c = y_r[tr.index], y_c[tr.index]
    yva_r, yva_c = y_r[va.index], y_c[va.index]
    yte_r, yte_c = y_r[te.index], y_c[te.index]

    cfg_args = p7.build_arg_parser().parse_args([])
    for k in ("fee_per_side", "max_positions", "initial_equity", "risk_fraction",
              "stop_loss", "take_profit", "sl_atr", "tp_atr", "trail_atr",
              "reversal_thr", "peak_score_thr", "peak_prox", "valley_boost",
              "tp_mode", "allow_short", "zz_pct", "pivot_w", "atr_w", "sq_win"):
        setattr(cfg_args, k, getattr(args, k))
    configs = p7.build_configs(cfg_args)

    model_rows, imp_rows, valid_grid, test_rows = [], [], [], []
    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        t = time.time()
        if name == "lightgbm":
            reg, clf, params, trials = p5.tune_lightgbm(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        else:
            reg, clf, params, trials = p5.tune_xgboost(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        fit_s = time.time() - t
        p5.record_importance(imp_rows, f"{name}", p5.gbdt_importance(reg, feats))

        rm = p5.regression_metrics(yte_r, reg.predict(Xte))
        head_acc = p5.classification_accuracy(yte_c, clf.predict_proba(Xte)[:, 1])
        model_rows.append({"model": name, "tuning_trials": len(trials),
                           "fit_seconds": round(fit_s, 1),
                           "test_directional_accuracy_pct": round(p5.direction_accuracy(
                               yte_r, reg.predict(Xte)), 2),
                           "test_direction_head_accuracy_pct": round(head_acc, 2),
                           "test_mae": round(rm["mae"], 6),
                           "test_rmse": round(rm["rmse"], 6),
                           "test_r2": round(rm["r2"], 6),
                           "best_params": json.dumps(params, default=str)})
        logger.info("[%s] fit %.1fs | TEST dir-head acc %.2f%% | DA %.2f%%",
                    name, fit_s, head_acc, model_rows[-1]["test_directional_accuracy_pct"])

        p_up_va = clf.predict_proba(Xva)[:, 1]
        p_up_te = clf.predict_proba(Xte)[:, 1]

        # ---- selection on VALID ONLY ----
        grid, best = select_on_validation(va, p_up_va, configs, args.thresholds, args)
        grid.insert(0, "model", name)
        valid_grid.append(grid)
        chosen_cfg = configs[best["config"]]
        thr = float(best["threshold"])

        # ---- single execution on TEST (never tuned on) ----
        trades, curve, perf = run_backtest(te, p_up_te, thr, chosen_cfg, args)
        row = {"model": name, "selected_config": best["config"],
               "selected_threshold": thr,
               "valid_selection_score": best["selection_score"],
               "valid_return_pct": best["cumulative_return_pct"],
               "num_trades": perf["num_trades"],
               "cumulative_return_pct": perf["cumulative_return_pct"],
               "win_rate_pct": perf["win_rate_pct"],
               "profit_factor": perf["profit_factor"],
               "avg_holding_days": perf["avg_holding_days"],
               "median_holding_days": perf["median_holding_days"],
               "max_holding_days": perf["max_holding_days"],
               "max_drawdown_pct": perf["max_drawdown_pct"],
               "sharpe": perf["sharpe"], "avg_return_pct": perf["avg_return_pct"],
               "final_equity": perf["final_equity"],
               "total_fees": perf["total_fees"],
               "exit_reasons": json.dumps(perf["exit_reasons"])}
        test_rows.append(row)
        logger.info("[TEST ] %s %s@%.2f -> ret %+7.3f%% win %5.1f%% PF %s hold %.2fd DD %.2f%%",
                    name, best["config"], thr, row["cumulative_return_pct"],
                    row["win_rate_pct"], row["profit_factor"],
                    row["avg_holding_days"], row["max_drawdown_pct"])

        if args.save_trades:
            pd.DataFrame(trades).to_csv(Path(args.outdir) / f"trades_test_{name}.csv",
                                        index=False)
            curve.to_csv(Path(args.outdir) / f"equity_test_{name}.csv", index=False)

    fx = load_fx(Path(args.fx))
    t0d = pd.Timestamp(te["DateTime"].min())
    t1d = pd.Timestamp(te["DateTime"].max())
    usd0, usd1 = fx_at(fx, t0d), fx_at(fx, t1d)
    gold0, gold1 = fx_at(fx, t0d, "gold_irt"), fx_at(fx, t1d, "gold_irt")
    fx_block: Dict[str, Any] = {
        "fx_available": fx is not None and usd0 is not None and usd1 is not None,
        "test_from": str(t0d.date()), "test_to": str(t1d.date()),
        "usd_irt_start": usd0, "usd_irt_end": usd1,
        "gold_irt_start": gold0, "gold_irt_end": gold1,
    }
    for row in test_rows:
        r = row["cumulative_return_pct"]
        row["usd_adjusted_return_pct"] = (round(usd_adjusted(r, usd0, usd1), 3)
                                          if fx_block["fx_available"] else None)
        if fx_block["fx_available"] and gold0 and gold1:
            row["gold_adjusted_return_pct"] = round(usd_adjusted(r, gold0, gold1), 3)
        else:
            row["gold_adjusted_return_pct"] = None

    return {"models": model_rows, "test": test_rows,
            "buy_hold_test_2025": buy_and_hold(df, t0d, t1d, args.fee_per_side),
            "buy_hold_multi_year": buy_and_hold(
                df, pd.Timestamp(tr["DateTime"].min()), t1d, args.fee_per_side),
            "validation_grid": [g.to_dict("records") for g in valid_grid],
            "features": feats, "microstructure_features": list(p8d.MICRO_FEATURES),
            "proxy_features": sorted(p8d.PROXY_FEATURES),
            "importance": imp_rows, "fx": fx_block,
            "split": {"train": len(tr), "valid": len(va), "test_2025": len(te)},
            "test_sessions": int(te["DateTime"].nunique()),
            "test_from": str(t0d.date()), "test_to": str(t1d.date()),
            "runtime_seconds": round(time.time() - t0, 1)}

def print_report(res: Dict[str, Any], args) -> None:
    test = pd.DataFrame(res["test"])
    fx = res["fx"]
    print("\n" + "=" * 132)
    print("  PHASE 8 - MULTI-YEAR OOS VALIDATION + TSE MICROSTRUCTURE + USD/GOLD BENCHMARK")
    print("=" * 132)
    print(f"  Split   : train {res['split']['train']:,} | valid {res['split']['valid']:,} | "
          f"TEST-2025 {res['split']['test_2025']:,} rows ({res['test_sessions']} sessions)")
    print(f"  Window  : {res['test_from']} .. {res['test_to']}  (2025 is NEVER tuned on)")
    print(f"  Features: {len(res['features'])} total, of which "
          f"{len(res['microstructure_features'])} microstructure "
          f"({len(res['proxy_features'])} are labelled PROXY: {res['proxy_features']})")

    print("-" * 132)
    print("  MODEL HEAD (evaluated once on TEST)")
    print(pd.DataFrame(res["models"])[
        ["model", "tuning_trials", "fit_seconds", "test_direction_head_accuracy_pct",
         "test_directional_accuracy_pct", "test_mae", "test_rmse", "test_r2"]
    ].to_string(index=False))

    print("-" * 132)
    print("  TEST 2025 - config & threshold chosen on VALIDATION only")
    cols = ["model", "selected_config", "selected_threshold", "num_trades",
            "cumulative_return_pct", "win_rate_pct", "profit_factor",
            "avg_holding_days", "max_drawdown_pct", "sharpe", "total_fees"]
    print(test[[c for c in cols if c in test.columns]].to_string(index=False))

    print("-" * 132)
    print("  USD / GOLD ADJUSTMENT")
    if fx["fx_available"]:
        dev = 100.0 * (fx["usd_irt_end"] / fx["usd_irt_start"] - 1.0)
        print(f"  USD/IRT  {fx['usd_irt_start']:,.0f} -> {fx['usd_irt_end']:,.0f} rial/USD "
              f"(devaluation {dev:+.2f} %)")
        if fx["gold_irt_start"] and fx["gold_irt_end"]:
            gdev = 100.0 * (fx["gold_irt_end"] / fx["gold_irt_start"] - 1.0)
            print(f"  Gold/IRT {fx['gold_irt_start']:,.0f} -> {fx['gold_irt_end']:,.0f} rial "
                  f"(appreciation {gdev:+.2f} %)")
        print(test[["model", "cumulative_return_pct", "usd_adjusted_return_pct",
                    "gold_adjusted_return_pct"]].to_string(index=False))
    else:
        print("  BLOCKED - no daily USD/IRT or gold history could be sourced.")
        print("  TGJU exposes current quotes only (every history route -> HTTP 404);")
        print("  Navasan requires an API key. No rate series was fabricated.")
        print(f"  Supply {args.fx} with columns date,usd_irt,gold_irt to unlock this block.")
        print("  ILLUSTRATIVE sensitivity (NOT a measurement) - IRT return converted at")
        print("  various assumed annual USD devaluation rates:")
        base = test["cumulative_return_pct"]
        for dev in (50, 100, 150, 200, 250, 300):
            adj = (1 + base / 100.0) / (1 + dev / 100.0) - 1
            print(f"      devaluation {dev:>4d}%  ->  USD-adjusted "
                  + ", ".join(f"{m}={a * 100:+7.2f}%" for m, a in zip(test["model"], adj)))

    print("-" * 132)
    print("  BUY & HOLD BENCHMARK (equal weight, same 1.25 % round-trip fee)")
    for label, key in (("multi-year  ", "buy_hold_multi_year"),
                       ("TEST 2025   ", "buy_hold_test_2025")):
        b = res.get(key) or {}
        if b:
            print(f"  {label} {b['start']} .. {b['end']}  "
                  f"gross {b['gross_equal_weight_pct']:+8.2f} %  "
                  f"net {b['net_of_fees_pct']:+8.2f} %  "
                  f"(median symbol {b['median_symbol_pct']:+.1f} %, "
                  f"range {b['worst_symbol_pct']:+.0f} % .. {b['best_symbol_pct']:+.0f} %)")
    print(f"  STRATEGY      TEST 2025  net of fees: "
          + ", ".join(f"{r['model']}={r['cumulative_return_pct']:+.2f} %"
                      for r in res["test"]))

    print("-" * 132)
    print("  FEATURE IMPORTANCE - microstructure highlighted")
    imp = pd.DataFrame(res["importance"])
    if len(imp):
        mean_share = imp.groupby("feature")["share_pct"].mean().sort_values(
            ascending=False)
        micro = set(res["microstructure_features"])
        proxy = set(res["proxy_features"])
        for rank, (f, s) in enumerate(mean_share.items(), 1):
            tag = ("  <== MICROSTRUCTURE (PROXY)" if f in proxy
                   else "  <== MICROSTRUCTURE" if f in micro else "")
            if rank <= 20 or f in micro:
                print(f"    {rank:>3}. {f:<28s} {s:6.3f}%{tag}")

    print("-" * 132)
    print(f"  REFERENCE  Phase 6 (2025-only data) : {PHASE6_BASELINE_PCT:+.3f} %")
    print(f"  REFERENCE  Phase 7 (2025-only data) : {PHASE7_BASELINE_PCT:+.3f} %")
    print("  NOTE: Phase 6/7 were built on the 2025-only dataset, so their numbers are")
    print("        NOT directly comparable to this multi-year run - different data,")
    print("        different split, different feature set.")
    print("=" * 132 + "\n")


def build_arg_parser():
    ap = argparse.ArgumentParser(description="Phase 8 OOS validation + FX benchmark.")
    ap.add_argument("--dataset", default=str(DATASET))
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--fx", default=str(DEFAULT_FX))
    ap.add_argument("--models", default="lightgbm,xgboost")
    ap.add_argument("--thresholds", default="0.55,0.60,0.65,0.70")
    ap.add_argument("--trials", type=int, default=12)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--fee-per-side", type=float, default=0.00625)
    ap.add_argument("--max-positions", type=int, default=5)
    ap.add_argument("--risk-fraction", type=float, default=0.8)
    ap.add_argument("--initial-equity", type=float, default=100000.0)
    ap.add_argument("--stop-loss", type=float, default=0.02)
    ap.add_argument("--take-profit", type=float, default=0.06)
    ap.add_argument("--sl-atr", type=float, default=1.5)
    ap.add_argument("--tp-atr", type=float, default=3.0)
    ap.add_argument("--tp-mode", default="trail", choices=["hard", "trail"])
    ap.add_argument("--trail-atr", type=float, default=2.0)
    ap.add_argument("--reversal-thr", type=float, default=0.50)
    ap.add_argument("--peak-score-thr", type=float, default=0.75)
    ap.add_argument("--peak-prox", type=float, default=0.02)
    ap.add_argument("--valley-boost", type=float, default=0.6)
    ap.add_argument("--zz-pct", type=float, default=0.06)
    ap.add_argument("--pivot-w", type=int, default=3)
    ap.add_argument("--atr-w", type=int, default=14)
    ap.add_argument("--sq-win", type=int, default=60)
    ap.add_argument("--no-micro", action="store_true", help="drop microstructure features")
    ap.add_argument("--with-news", action="store_true", help="add 2025-only news features")
    ap.add_argument("--allow-short", action="store_true")
    ap.add_argument("--save-trades", action="store_true")
    return ap


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    args = build_arg_parser().parse_args(argv)
    args.thresholds = [float(t) for t in str(args.thresholds).split(",") if t.strip()]
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    res = run(args)
    pd.DataFrame(res["test"]).to_csv(outdir / "phase8_test_performance.csv", index=False)
    if res["importance"]:
        pd.DataFrame(res["importance"]).to_csv(
            outdir / "phase8_feature_importance.csv", index=False)
    (outdir / "phase8_metrics.json").write_text(
        json.dumps(res, indent=2, default=str), encoding="utf-8")
    print_report(res, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())