"""
phase6_daily_strategy.py
------------------------
Phase 6: threshold-based trading strategy engine on daily bars (with a 1H run for
comparison, same code path).

Pipeline
    1. load the resampled bar frame (1D default, 1H via --timeframe)
    2. strict chronological split; random-search tuning scored on validation only
    3. direction probabilities from LightGBM / XGBoost
    4. probability-threshold sweep (0.55 ... 0.75) -> signals, DA, precision
    5. event-driven backtest: enter next bar's open, per-bar stop-loss / take-profit
       / trailing exit, Iran market round-trip fee, portfolio equity curve
    6. cumulative return, win rate, profit factor, max drawdown, Sharpe

Deliverables (under --outdir):
    phase6_trading_performance.csv   threshold sweep x timeframe
    trades_<tf>.csv, equity_<tf>.csv, phase6_metrics_<tf>.json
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
if str(MODELS_DIR) not in sys.path:
    sys.path.insert(0, str(MODELS_DIR))

import phase5_benchmark_1h as p5  # noqa: E402  (shared tuning / metric helpers)

logger = logging.getLogger("phase6")

DATA = {
    "1d": REPO_ROOT / ".cache" / "phase6" / "merged_stock_news_1d.parquet",
    "1h": REPO_ROOT / ".cache" / "phase5" / "merged_stock_news_1h.parquet",
}
OUTDIR = REPO_ROOT / ".cache" / "phase6"
FULL = list(p5.FULL)
TECH_ONLY = list(p5.TECH_ONLY)
TRADING_DAYS = 252  # annualisation factor for the Sharpe ratio


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def load_bars(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    df = df.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)
    logger.info("Loaded %s: %d bars | %d tickers | %s .. %s", path.name, len(df),
                df["Symbol"].nunique(), df["DateTime"].min(), df["DateTime"].max())
    return df
# ---------------------------------------------------------------------------
# Strategy engine
# ---------------------------------------------------------------------------
def chrono_split(n: int, train: float = 0.70, valid: float = 0.15):
    idx = np.arange(n, dtype=np.int64)
    c1, c2 = int(n * train), int(n * (train + valid))
    return idx[:c1], idx[c1:c2], idx[c2:]
def performance_metrics(trades: List[Dict[str, Any]], curve: pd.DataFrame,
                        initial_equity: float) -> Dict[str, float]:
    """Standard trading-performance statistics for one strategy configuration."""
    out: Dict[str, float] = {"num_trades": len(trades)}
    if not trades:
        out.update({"cumulative_return_pct": 0.0, "win_rate_pct": 0.0, "profit_factor": 0.0,
                    "max_drawdown_pct": 0.0, "sharpe": 0.0, "avg_return_pct": 0.0,
                    "final_equity": initial_equity})
        return out
    pnls = np.array([t["net_pnl"] for t in trades], dtype=float)
    rets = np.array([t["return_pct"] for t in trades], dtype=float)
    wins, losses = pnls[pnls > 0], pnls[pnls < 0]
    final = float(curve["equity"].iloc[-1]) if len(curve) else initial_equity

    eq = curve["equity"].astype(float)
    peak = eq.cummax()
    drawdown = (eq - peak) / peak
    daily = eq.pct_change().dropna()
    sharpe = float(daily.mean() / daily.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(daily) > 1 and daily.std(ddof=1) > 0 else 0.0

    out.update({
        "cumulative_return_pct": round(100.0 * (final / initial_equity - 1.0), 3),
        "final_equity": round(final, 2),
        "win_rate_pct": round(100.0 * float((pnls > 0).mean()), 2),
        "profit_factor": round(float(wins.sum() / abs(losses.sum())), 3) if losses.size else float("inf"),
        "max_drawdown_pct": round(100.0 * float(drawdown.min()), 3),
        "sharpe": round(sharpe, 3),
        "avg_return_pct": round(float(rets.mean()), 3),
        "total_fees": round(float(sum(t["fee"] for t in trades)), 2),
        "exit_reasons": {},
    })
    reasons: Dict[str, int] = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    out["exit_reasons"] = reasons
    return out
class Backtester:
    """Event-driven bar backtester with fees, stop-loss, take-profit and trailing.

    Cost model : `fee_pct` per side, i.e. 2 x fee_pct round trip
                 (default 0.625%/side = 1.25% round trip, Iran market).
    Exits      : stop and target are evaluated intrabar on every bar after entry;
                 if both are touched in the same bar the STOP is assumed to fire
                 first (pessimistic). Otherwise the position closes at that bar's
                 close, or trails when `trail_pct` > 0.
    Sizing     : `risk_fraction` of equity split over `max_positions` slots.
    """

    def __init__(self, fee_pct: float = 0.00625, stop_loss: float = 0.02,
                 take_profit: float = 0.06, trail_pct: float = 0.0,
                 max_positions: int = 5, allow_short: bool = False,
                 initial_equity: float = 100_000.0, risk_fraction: float = 0.8):
        self.fee = fee_pct
        self.sl = stop_loss
        self.tp = take_profit
        self.trail = trail_pct
        self.max_positions = max_positions
        self.allow_short = allow_short
        self.equity0 = initial_equity
        self.risk_fraction = risk_fraction

    def _exit_price(self, bar: pd.Series, pos: Dict[str, Any]):
        """(reason, price) when the open position must close on this bar."""
        if pos["side"] == 1:
            if bar["Low"] <= pos["stop"]:
                return "stop_loss", pos["stop"]
            if bar["High"] >= pos["target"]:
                return "take_profit", pos["target"]
            if self.trail > 0:
                if bar["High"] > pos["peak"]:
                    pos["peak"] = float(bar["High"])
                    pos["stop"] = max(pos["stop"], pos["peak"] * (1 - self.trail))
                if bar["Low"] <= pos["stop"]:
                    return "trail_stop", pos["stop"]
        else:
            if bar["High"] >= pos["stop"]:
                return "stop_loss", pos["stop"]
            if bar["Low"] <= pos["target"]:
                return "take_profit", pos["target"]
        return None, 0.0

    def _record_close(self, trades: List[Dict[str, Any]], pos: Dict[str, Any], px: float,
                      reason: str, exit_date: Any, bar_index: int, cash: float) -> float:
        gross = (px - pos["entry_price"]) * pos["shares"] * pos["side"]
        fee = abs(px) * pos["shares"] * self.fee
        cash += gross - fee
        notional = pos["entry_price"] * pos["shares"]
        trades.append({
            "exit_date": str(pd.Timestamp(exit_date).date()), "symbol": pos["symbol"],
            "side": "long" if pos["side"] == 1 else "short",
            "entry_date": pos["entry_date"], "entry_price": round(pos["entry_price"], 4),
            "exit_price": round(px, 4), "shares": round(pos["shares"], 2),
            "reason": reason, "gross_pnl": round(gross, 2), "fee": round(fee, 2),
            "net_pnl": round(gross - fee, 2),
            "return_pct": round(100.0 * (gross - fee) / max(notional, 1e-9), 3),
            "bars_held": bar_index - pos["entry_index"]})
        return cash
    def run(self, bars: pd.DataFrame, signals: Dict[Tuple[str, Any], Dict[str, float]]
                ) -> Tuple[List[Dict[str, Any]], pd.DataFrame]:
            """Walk the test bars day by day: manage positions, then fill new signals.
    
            A signal produced on bar t is filled at the OPEN of bar t+1, so the model
            never trades on information from inside its own execution bar.
            """
            cash = self.equity0
            open_pos: Dict[str, Dict[str, Any]] = {}
            trades: List[Dict[str, Any]] = []
            curve: List[Dict[str, Any]] = []
            all_dates = sorted(bars["DateTime"].unique())
            by_date = {d: bars[bars["DateTime"] == d] for d in all_dates}
    
            def marked_equity(closes: Dict[str, float]) -> float:
                return cash + sum((closes.get(sym, p["entry_price"]) - p["entry_price"])
                                  * p["shares"] * p["side"] for sym, p in open_pos.items())
    
            for i, date in enumerate(all_dates):
                day = by_date[date]
                prev = all_dates[i - 1] if i > 0 else None
                closes = {str(r["Symbol"]): float(r["Close"]) for _, r in day.iterrows()}
    
                # 1) manage open positions on today's bar (exits before new entries)
                for sym, pos in list(open_pos.items()):
                    row = day[day["Symbol"] == sym]
                    if row.empty:
                        continue
                    reason, px = self._exit_price(row.iloc[0], pos)
                    if reason:
                        cash = self._record_close(trades, pos, px, reason, date, i, cash)
                        del open_pos[sym]
    
                # 2) entries filled at today's open from the previous bar's signal
                if prev is not None and len(open_pos) < self.max_positions:
                    equity_now = marked_equity(closes)
                    slot = equity_now * self.risk_fraction / max(1, self.max_positions)
                    for _, srow in day.iterrows():
                        sym = srow["Symbol"]
                        if sym in open_pos or len(open_pos) >= self.max_positions:
                            continue
                        sig = signals.get((sym, prev))
                        if sig is None:
                            continue
                        p_up, thr = sig["p_up"], sig["threshold"]
                        side = 1 if p_up >= thr else (
                            -1 if (self.allow_short and p_up <= 1 - thr) else 0)
                        if side == 0:
                            continue
                        px = float(srow["Open"])
                        if px <= 0:
                            continue
                        shares = slot / px
                        cash -= px * shares * self.fee          # entry-side cost
                        open_pos[sym] = {
                            "symbol": sym, "side": side, "entry_price": px, "shares": shares,
                            "entry_date": str(pd.Timestamp(date).date()), "entry_index": i,
                            "stop": px * (1 - self.sl) if side == 1 else px * (1 + self.sl),
                            "target": px * (1 + self.tp) if side == 1 else px * (1 - self.tp),
                            "peak": px}
    
                curve.append({"date": str(pd.Timestamp(date).date()),
                              "equity": round(marked_equity(closes), 2),
                              "open_positions": len(open_pos)})
    
            # 3) liquidate whatever is still open at the final close
            if open_pos:
                last = by_date[all_dates[-1]]
                last_date = all_dates[-1]
                for sym, pos in list(open_pos.items()):
                    row = last[last["Symbol"] == sym]
                    px = float(row.iloc[0]["Close"]) if not row.empty else pos["entry_price"]
                    cash = self._record_close(trades, pos, px, "end_of_test", last_date,
                                              len(all_dates), cash)
                    del open_pos[sym]
                if curve:
                    curve[-1]["equity"] = round(cash, 2)
                    curve[-1]["open_positions"] = 0
    
            return trades, pd.DataFrame(curve)
def signal_stats(p_up: np.ndarray, y_true: np.ndarray, thr: float) -> Dict[str, Any]:
    """High-confidence signal statistics for one probability threshold."""
    long_mask = p_up >= thr
    short_mask = p_up <= 1.0 - thr
    both = long_mask | short_mask
    n = int(both.sum())
    out: Dict[str, Any] = {"threshold": thr, "n_signals": n,
                           "n_long": int(long_mask.sum()), "n_short": int(short_mask.sum()),
                           "coverage_pct": round(100.0 * n / len(p_up), 2)}
    if n == 0:
        out.update({"signal_da_pct": float("nan"), "precision_up_pct": float("nan"),
                    "avg_confidence": float("nan")})
        return out
    hit = np.where(long_mask[both], y_true[both] > 0.5, y_true[both] <= 0.5)
    up_only = int(long_mask.sum())
    out["signal_da_pct"] = round(float(np.mean(hit) * 100.0), 2)
    out["precision_up_pct"] = (round(float(np.mean(y_true[long_mask] > 0.5) * 100.0), 2)
                               if up_only else None)
    out["avg_confidence"] = round(float(np.mean(np.maximum(p_up[both], 1 - p_up[both])) * 100.0), 2)
    return out


def sweep_threshold(test: pd.DataFrame, p_up: np.ndarray, thr: float, args, tf: str,
                    model: str) -> Dict[str, Any]:
    """One (model, threshold) configuration: signal stats + full backtest."""
    yte_c = test["target_direction"].to_numpy(dtype=np.float32)
    ss = signal_stats(p_up, yte_c, thr)
    signals = {(str(r["Symbol"]), r["DateTime"]): {"p_up": float(pu), "threshold": thr}
               for (_, r), pu in zip(test.iterrows(), p_up)}
    bt = Backtester(fee_pct=args.fee_per_side, stop_loss=args.stop_loss,
                    take_profit=args.take_profit, trail_pct=args.trail,
                    max_positions=args.max_positions, allow_short=args.allow_short,
                    initial_equity=args.initial_equity, risk_fraction=args.risk_fraction)
    trades, curve = bt.run(test, signals)
    perf = performance_metrics(trades, curve, args.initial_equity)
    if args.save_trades:
        pd.DataFrame(trades).to_csv(Path(args.outdir) / f"trades_{tf}_{model}_thr{thr}.csv",
                                    index=False)
        curve.to_csv(Path(args.outdir) / f"equity_{tf}_{model}_thr{thr}.csv", index=False)
    return {"timeframe": tf, "model": model, **ss,
            "num_trades": perf["num_trades"],
            "cumulative_return_pct": perf["cumulative_return_pct"],
            "win_rate_pct": perf["win_rate_pct"], "profit_factor": perf["profit_factor"],
            "max_drawdown_pct": perf["max_drawdown_pct"], "sharpe": perf["sharpe"],
            "avg_return_pct": perf["avg_return_pct"], "final_equity": perf["final_equity"],
            "total_fees": perf.get("total_fees", 0.0)}
def run_timeframe(args: argparse.Namespace, tf: str) -> Dict[str, Any]:
    """Train, threshold-sweep and backtest one timeframe end to end."""
    t0 = time.time()
    data = Path(args.data) if args.data else DATA[tf]
    df = load_bars(data)
    tr_i, va_i, te_i = chrono_split(len(df))
    X = df[FULL].to_numpy(dtype=np.float32)
    y_r = df["target_return"].to_numpy(dtype=np.float32)
    y_c = df["target_direction"].to_numpy(dtype=np.float32)
    Xtr, Xva, Xte = X[tr_i], X[va_i], X[te_i]
    ytr_r, ytr_c, yva_r, yva_c = y_r[tr_i], y_c[tr_i], y_r[va_i], y_c[va_i]
    yte_r = y_r[te_i]
    majority = float(np.mean(y_c[te_i] > 0.5)) * 100.0
    logger.info("[%s] split %d/%d/%d | test up-share %.2f%%", tf, len(tr_i), len(va_i),
                len(te_i), majority)

    test = df.iloc[te_i].copy()
    test["DateTime"] = pd.to_datetime(test["DateTime"])
    model_rows: List[Dict[str, Any]] = []
    sweep_rows: List[Dict[str, Any]] = []
    importance_rows: List[Dict[str, Any]] = []

    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        t = time.time()
        if name == "lightgbm":
            reg, clf, params, trials = p5.tune_lightgbm(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c,
                                                        args.trials, args.seed)
            ckpt = ("lightgbm_reg.txt", "lightgbm_dir.txt")
        else:
            reg, clf, params, trials = p5.tune_xgboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c,
                                                       args.trials, args.seed)
            ckpt = ("xgboost_reg.ubj", "xgboost_dir.ubj")
        fit_s = time.time() - t
        p_up = clf.predict_proba(Xte)[:, 1]
        pred_reg = reg.predict(Xte)
        rm = p5.regression_metrics(yte_r, pred_reg)
        model_rows.append({
            "timeframe": tf, "model": name, "rows_train": len(tr_i), "rows_test": len(te_i),
            "directional_accuracy_pct": round(p5.direction_accuracy(yte_r, pred_reg), 2),
            "direction_head_accuracy_pct": round(p5.classification_accuracy(y_c[te_i], p_up), 2),
            "majority_class_pct": round(100.0 - majority, 2),
            "mae": round(rm["mae"], 6), "rmse": round(rm["rmse"], 6),
            "r2": round(rm["r2"], 6), "fit_seconds": round(fit_s, 1),
            "tuning_trials": len(trials), "best_params": json.dumps(params, default=str)})
        logger.info("[%s] %s DA=%.2f%% head_acc=%.2f%% MAE=%.6f (%.1fs)", tf, name,
                    model_rows[-1]["directional_accuracy_pct"],
                    model_rows[-1]["direction_head_accuracy_pct"],
                    model_rows[-1]["mae"], fit_s)
        p5.record_importance(importance_rows, f"{tf}/{name}", p5.gbdt_importance(reg, FULL))
        for thr in args.thresholds:
            sweep_rows.append(sweep_threshold(test, p_up, thr, args, tf, name))
            s = sweep_rows[-1]
            logger.info("[%s] %s thr=%.2f signals=%3d sigDA=%s trades=%3d ret=%+8.2f%% "
                        "PF=%s DD=%s%%", tf, name, thr, s["n_signals"],
                        f'{s["signal_da_pct"]:.1f}', s["num_trades"],
                        s["cumulative_return_pct"], s["profit_factor"],
                        s["max_drawdown_pct"])
        if args.save_models:
            if name == "lightgbm":
                reg.booster_.save_model(str(Path(args.outdir) / f"{tf}_lightgbm_reg.txt"))
                clf.booster_.save_model(str(Path(args.outdir) / f"{tf}_lightgbm_dir.txt"))
            else:
                reg.save_model(str(Path(args.outdir) / f"{tf}_xgboost_reg.ubj"))
                clf.save_model(str(Path(args.outdir) / f"{tf}_xgboost_dir.ubj"))

    return {"timeframe": tf, "models": model_rows, "sweep": sweep_rows,
            "importance": importance_rows, "runtime_seconds": round(time.time() - t0, 1),
            "split": {"train": len(tr_i), "valid": len(va_i), "test": len(te_i)},
            "test_majority_pct": round(100.0 - majority, 2)}
def print_report(runs: List[Dict[str, Any]], sweep: pd.DataFrame, args) -> None:
    print("\n" + "=" * 126)
    print("  PHASE 6 - TRADING STRATEGY ENGINE (daily bars, threshold signals, fee-aware backtest)")
    print("=" * 126)
    for r in runs:
        print(f"\n  [{r['timeframe'].upper()}] split {r['split']} | test majority class "
              f"{r['test_majority_pct']:.2f}% | runtime {r['runtime_seconds']}s")
        m = pd.DataFrame(r["models"])
        print(m[["model", "rows_train", "rows_test", "directional_accuracy_pct",
                 "direction_head_accuracy_pct", "majority_class_pct", "mae", "rmse", "r2",
                 "fit_seconds"]].to_string(index=False))
    print("-" * 126)
    print("  THRESHOLD SWEEP - high-confidence signals and trading performance")
    cols = ["timeframe", "model", "threshold", "n_signals", "n_long", "signal_da_pct",
            "precision_up_pct", "coverage_pct", "num_trades", "cumulative_return_pct",
            "win_rate_pct", "profit_factor", "max_drawdown_pct", "sharpe"]
    print(sweep[[c for c in cols if c in sweep.columns]].to_string(index=False))
    print("-" * 126)
    print(f"  Backtest assumptions: round-trip fee {100 * 2 * args.fee_per_side:.2f}% | "
          f"stop-loss {100 * args.stop_loss:.0f}% | take-profit {100 * args.take_profit:.0f}% | "
          f"trailing {100 * args.trail:.0f}% | max {args.max_positions} positions | "
          f"capital {args.initial_equity:,.0f}")
    if not sweep.empty:
        best = sweep.loc[sweep["cumulative_return_pct"].idxmax()]
        print(f"  BEST CONFIGURATION: {best['timeframe']} / {best['model']} @ p>={best['threshold']:.2f} "
              f"-> return {best['cumulative_return_pct']:+.2f}%, win rate {best['win_rate_pct']:.1f}%, "
              f"PF {best['profit_factor']}, maxDD {best['max_drawdown_pct']:.1f}%, Sharpe {best['sharpe']}")
    print("=" * 126 + "\n")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Phase 6 strategy engine (1D primary, 1H comparison).")
    ap.add_argument("--timeframes", default="1d,1h", help="comma list of timeframes to run")
    ap.add_argument("--data", default=None, help="explicit dataset (single timeframe only)")
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--models", default="lightgbm,xgboost")
    ap.add_argument("--thresholds", default="0.55,0.60,0.65,0.70,0.75")
    ap.add_argument("--fee-per-side", type=float, default=0.00625, help="0.625% -> 1.25% round trip")
    ap.add_argument("--stop-loss", type=float, default=0.02)
    ap.add_argument("--take-profit", type=float, default=0.06)
    ap.add_argument("--trail", type=float, default=0.0, help="trailing stop distance (0 = off)")
    ap.add_argument("--max-positions", type=int, default=5)
    ap.add_argument("--risk-fraction", type=float, default=0.8, help="equity share deployed")
    ap.add_argument("--initial-equity", type=float, default=100_000.0)
    ap.add_argument("--allow-short", action="store_true")
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--save-trades", action="store_true")
    ap.add_argument("--save-models", action="store_true")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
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

    runs, sweeps, imps = [], [], []
    for tf in [t.strip() for t in str(args.timeframes).split(",") if t.strip()]:
        res = run_timeframe(args, tf)
        runs.append(res)
        sweeps.extend(res["sweep"])
        imps.extend(res["importance"])

    sweep_df = pd.DataFrame(sweeps)
    sweep_df.to_csv(outdir / "phase6_trading_performance.csv", index=False)
    if imps:
        pd.DataFrame(imps).to_csv(outdir / "phase6_feature_importance.csv", index=False)
    (outdir / "phase6_metrics.json").write_text(
        json.dumps({"runs": [{k: v for k, v in r.items() if k != "importance"} for r in runs],
                    "sweep": sweeps, "config": vars(args)}, indent=2, default=str),
        encoding="utf-8")
    print_report(runs, sweep_df, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
