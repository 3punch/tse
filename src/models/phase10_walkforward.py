"""
phase10_walkforward.py
----------------------
Phase 10: consolidate the market-regime filter and prove it over MULTIPLE
out-of-sample years (2022-2025) with realistic execution frictions.

1. INDEX DATA
   No public TEDPIX series exists (verified: Yahoo has no Iran index - `^IRX` is
   the US 13-week bill; stooq is behind a JS wall; TGJU exposes no index
   instruments). A real index is therefore NOT fabricated.
   `load_index()` reads a CSV `date,close` at `--index` (one column of the true
   index) and, when present, the regime becomes fully exogenous. Without it the
   filter falls back to robustly-built PROXIES, and several are cross-checked:
       ew20      equal-weighted mean of all 20 tickers (Phase 9 behaviour)
       median20  cross-sectional median - outlier-robust
       sector    mean of the 6 TSE sector composites (sector regime)
       split-half odd vs even tickers - self-reference control

2. WALK-FORWARD 2022-2025
   For each year Y:   train = everything before the validation window
                      valid = 6 months immediately before Y
                      test  = calendar year Y (executed ONCE)
   Hyper-parameters and (config, threshold) are chosen on that year's
   validation slice; no year informs another year's choices.

3. EXECUTION FRICTION
   * `slippage_bps` charged adversely on every entry and every exit
   * `gap_execution`: if a bar OPENS beyond the stop/target level the position is
     filled at the OPEN (worse), not at the perfect trigger price - this is the
     Iranian limit-down queue failure mode
   * `--no-friction` reproduces the frictionless Phase-9 numbers for comparison

4. AUDIT
   Per-year and aggregate: annualised return, MaxDD, Sharpe, Calmar, PF, fees,
   plus a PASS/FAIL on "Sharpe > 1.0 AND MaxDD < 10 %" in every window.

Usage:
    python src/models/phase10_walkforward.py --slippage-bps 20
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT / "src" / "models"), str(REPO_ROOT / "src" / "data_processing")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import phase5_benchmark_1h as p5  # noqa: E402
import phase7_swing_strategy as p7  # noqa: E402
import phase8_dataset as p8d  # noqa: E402
import phase8_validate as p8v  # noqa: E402
import phase9_risk as p9  # noqa: E402

logger = logging.getLogger("phase10")

DATASET = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"
OUTDIR = REPO_ROOT / ".cache" / "phase10"
DEFAULT_INDEX = REPO_ROOT / ".cache" / "phase10" / "tedpix_index.csv"

SECTOR_MAP = {
    "Khodro": ["خودرو"],
    "Bank": ["وامید", "وبملت"],
    "Bimeh": ["بپاس"],
    "Daru": [],
    "Petrochemic": ["تاپیکو", "شبندر", "شتران", "شستا", "شپنا", "فارس",
                    "پارس", "پارسان", "مارون"],
    "Felez": ["فملی", "فولاد", "میدکو", "وغدیر", "کگل", "کگهر", "کچاد"],
}

# TSE sector index style mapping (for documentation; no sector index data exists)
SECTOR_INDEX_NAME = {"Khodro": "Khodro", "Bank": "Bank", "Bimeh": "Bimeh",
                     "Daru": "Daru", "Petrochemic": "Petrochemic",
                     "Felez": "Felez"}


def load_index(path: Path) -> Optional[pd.DataFrame]:
    """Load a REAL index series (`date,close`). None when unavailable."""
    p = Path(path)
    if not p.exists():
        logger.warning("No index file at %s -> regime falls back to PROXIES", p)
        return None
    df = pd.read_csv(p)
    df.columns = [c.strip().lower() for c in df.columns]
    if not {"date", "close"} <= set(df.columns):
        logger.warning("index file needs columns date,close")
        return None
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    logger.info("REAL INDEX loaded: %d rows %s .. %s", len(df),
                df["date"].min().date(), df["date"].max().date())
    return df.sort_values("date").reset_index(drop=True)

# ---------------------------------------------------------------------------
# Regime sources: a REAL index when supplied, otherwise cross-checked proxies
# ---------------------------------------------------------------------------
def _regime_from_index(idx: pd.Series, sma_win: int, vol_win: int,
                       vol_q: float, dates: pd.Index) -> pd.Series:
    sma = idx.rolling(sma_win, min_periods=sma_win // 2).mean()
    vol = idx.pct_change().rolling(vol_win, min_periods=vol_win // 2).std() * np.sqrt(252)
    cap = vol.rolling(252, min_periods=60).quantile(vol_q)
    return pd.Series((idx >= sma) & (vol <= cap), index=dates)


def build_regimes(feat: pd.DataFrame, index_df: Optional[pd.DataFrame],
                  sma_win: int, vol_win: int, vol_q: float) -> Dict[str, Dict]:
    """Return {source_name: {Timestamp: regime}} for every available source."""
    wide = feat.pivot_table(index="DateTime", columns="Symbol", values="Close").sort_index()
    norm = wide / wide.iloc[0]
    dates = wide.index
    out: Dict[str, Dict] = {}

    if index_df is not None:
        s = index_df.set_index("date")["close"].reindex(dates).ffill().bfill()
        out["real_index"] = {d: int(v) for d, v in
                             _regime_from_index(s, sma_win, vol_win, vol_q, dates).items()
                             if pd.notna(v)}
        logger.info("regime source 'real_index': exogenous, %d sessions", len(out["real_index"]))

    out["ew20"] = {d: int(v) for d, v in _regime_from_index(
        norm.mean(axis=1), sma_win, vol_win, vol_q, dates).items() if pd.notna(v)}

    med = norm.median(axis=1)
    out["median20"] = {d: int(v) for d, v in _regime_from_index(
        med, sma_win, vol_win, vol_q, dates).items() if pd.notna(v)}

    cols = list(wide.columns)
    odd, even = cols[0::2], cols[1::2]
    out["split_half_odd"] = {d: int(v) for d, v in _regime_from_index(
        norm[odd].mean(axis=1), sma_win, vol_win, vol_q, dates).items() if pd.notna(v)}
    out["split_half_even"] = {d: int(v) for d, v in _regime_from_index(
        norm[even].mean(axis=1), sma_win, vol_win, vol_q, dates).items() if pd.notna(v)}

    sec_series = []
    for cat, syms in SECTOR_MAP.items():
        use = [s for s in syms if s in norm.columns]
        if use:
            sec_series.append(norm[use].mean(axis=1))
    if sec_series:
        sec = pd.concat(sec_series, axis=1).mean(axis=1)
        out["sector"] = {d: int(v) for d, v in _regime_from_index(
            sec, sma_win, vol_win, vol_q, dates).items() if pd.notna(v)}

    base = pd.Series(out["ew20"])
    for k, v in out.items():
        agree = float((pd.Series(v).reindex(base.index) == base).mean())
        logger.info("regime '%-16s' risk-on %.1f%% | agreement with ew20 %.1f%%",
                    k, 100.0 * pd.Series(v).mean(), 100.0 * agree)
    return out


# ---------------------------------------------------------------------------
# Execution frictions
# ---------------------------------------------------------------------------
class ExecutionEngine(p9.RiskManagedEngine):
    """Adds adverse slippage on every fill and gap-through-stop execution."""

    def __init__(self, *, slippage_bps: float = 0.0, gap_execution: bool = True, **kw):
        super().__init__(**kw)
        self.slip = float(slippage_bps) / 10000.0
        self.gap_execution = bool(gap_execution)
        self.n_gap_fills = 0
        self.gap_penalty_irt = 0.0

    def entry_fill(self, px: float, side: int) -> float:
        return px * (1.0 - self.slip) if side == 1 else px * (1.0 + self.slip)

    def _manage(self, bar, pos, sig_now):
        hit = super()._manage(bar, pos, sig_now)
        if hit is None:
            return None
        reason, px = hit
        side = pos["side"]
        o = float(bar["Open"])
        # gap: the session OPENED beyond the level -> fill at the OPEN, not the trigger
        if self.gap_execution and reason in ("stop_loss", "trail_stop", "take_profit"):
            # A long fills worse when the OPEN is already below a stop / above a
            # target; a short is the mirror image. Non-triggering opens are ignored.
            if side == 1:
                gapped = (o <= px) if reason != "take_profit" else (o >= px)
            else:
                gapped = (o >= px) if reason != "take_profit" else (o <= px)
            if gapped:
                self.n_gap_fills += 1
                self.gap_penalty_irt += abs(o - px) * pos["shares"]
                px = o
                reason = reason + "_gap"
        px = px * (1.0 - self.slip) if side == 1 else px * (1.0 + self.slip)
        return reason, px

# ---------------------------------------------------------------------------
# Frame / splits
# ---------------------------------------------------------------------------
def build_frame(args, index_df):
    df = pd.read_parquet(args.dataset)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    micro = [c for c in p8d.MICRO_FEATURES if c not in p9.DROPPED_PROXIES]
    df = df.drop(columns=[c for c in p9.DROPPED_PROXIES if c in df.columns])
    df = p7.add_swing_features(df, zz_pct=args.zz_pct, pivot_w=args.pivot_w,
                               atr_w=args.atr_w, sq_win=args.sq_win)
    keep = list(p5.TECH) + list(p7.SWING_FEATURES) + micro
    for c in keep:
        df[c] = pd.to_numeric(df[c], errors="coerce").replace(
            [np.inf, -np.inf], np.nan).fillna(0.0)
    df = df.dropna(subset=["target_return", "target_direction"]).reset_index(drop=True)
    regimes = build_regimes(df, index_df, args.sma_win, args.vol_win, args.vol_q)
    return df, keep, regimes


def year_split(df, year: int, valid_months: int):
    y_start = pd.Timestamp(f"{year}-01-01")
    y_end = pd.Timestamp(f"{year}-12-31")
    v_start = (y_start - pd.DateOffset(months=valid_months)).normalize()
    tr = df[df["DateTime"] < v_start]
    va = df[(df["DateTime"] >= v_start) & (df["DateTime"] < y_start)]
    te = df[(df["DateTime"] >= y_start) & (df["DateTime"] <= y_end)]
    return tr, va, te


def run_backtest(bars, p_up, threshold, cfg, args, atr_ref, regimes, friction):
    signals = p8v.build_signal_map(bars, p_up, threshold)
    eng = ExecutionEngine(slippage_bps=args.slippage_bps if friction else 0.0,
                          gap_execution=friction, atr_ref=atr_ref,
                          regimes=regimes, **cfg)
    trades, curve = eng.run(bars, signals)
    perf = p7.performance_metrics(trades, curve, args.initial_equity)
    perf["calmar"] = round(p9.calmar(perf["cumulative_return_pct"],
                                     perf["max_drawdown_pct"]), 3)
    perf["gap_fills"] = int(eng.n_gap_fills)
    perf["gap_penalty_irt"] = round(float(eng.gap_penalty_irt), 2)
    n_sess = int(bars["DateTime"].nunique())
    if n_sess > 0 and perf["final_equity"] > 0:
        yrs = n_sess / 252.0
        perf["annualised_return_pct"] = round(
            100.0 * ((perf["final_equity"] / args.initial_equity) ** (1.0 / yrs) - 1.0), 3)
    else:
        perf["annualised_return_pct"] = 0.0
    perf["sessions"] = n_sess
    return trades, curve, perf


def buy_hold_year(df, year, fee):
    d = df[(df["DateTime"] >= pd.Timestamp(f"{year}-01-01"))
           & (df["DateTime"] <= pd.Timestamp(f"{year}-12-31"))]
    return p8v.buy_and_hold(d, d["DateTime"].min(), d["DateTime"].max(), fee)

def run(args) -> Dict[str, Any]:
    t0 = time.time()
    index_df = load_index(Path(args.index))
    df, feats, regimes = build_frame(args, index_df)
    source = args.regime_source
    if source not in regimes:
        raise SystemExit(f"regime source '{source}' not in "
                         f"{sorted(regimes)}")
    reg = regimes[source]
    logger.info("Using regime source '%s' (%d sessions)", source, len(reg))
    logger.info("Feature set: %d", len(feats))

    configs = p9.build_configs(args)
    rows, bh_rows, diag = [], [], []
    for year in args.years:
        tr, va, te = year_split(df, int(year), args.valid_months)
        if len(tr) < 500 or len(va) < 100 or len(te) < 100:
            logger.warning("year %s skipped (tr=%d va=%d te=%d)", year,
                           len(tr), len(va), len(te))
            continue
        X = df[feats].to_numpy(dtype=np.float32)
        y_r = df["target_return"].to_numpy(dtype=np.float32)
        y_c = df["target_direction"].to_numpy(dtype=np.float32)
        Xtr, Xva, Xte = X[tr.index], X[va.index], X[te.index]
        atr_ref = tr.groupby("Symbol")["atr_pct"].median().to_dict()
        t = time.time()
        reg_m, clf, params, trials = p5.tune_lightgbm(
            Xtr, y_r[tr.index], y_c[tr.index], Xva, y_r[va.index], y_c[va.index],
            args.trials, args.seed)
        p_up_va = clf.predict_proba(Xva)[:, 1]
        p_up_te = clf.predict_proba(Xte)[:, 1]
        head = p5.classification_accuracy(y_c[te.index], p_up_te)
        logger.info("[%s] train %d | valid %d (%s..%s) | test %d rows %d sess | "
                    "dir-head %.2f%% | fit %.0fs", year, len(tr), len(va),
                    va["DateTime"].min().date(), va["DateTime"].max().date(),
                    len(te), te["DateTime"].nunique(), head, time.time() - t)

        grid = []
        for cname, cfg in configs.items():
            for thr in args.thresholds:
                _, _, perf = run_backtest(va, p_up_va, thr, cfg, args, atr_ref, reg, True)
                grid.append({"year": year, "config": cname, "threshold": thr,
                             "score": round(p9.selection_score(perf, args.dd_penalty), 3),
                             "valid_return_pct": perf["cumulative_return_pct"],
                             "valid_maxdd_pct": perf["max_drawdown_pct"],
                             "valid_calmar": perf["calmar"],
                             "valid_trades": perf["num_trades"]})
        gdf = pd.DataFrame(grid)
        # A do-nothing configuration scores 0.0, which beats any negative
        # validation return. Require a real trade count so the objective cannot
        # be won by standing aside.
        live = gdf[gdf["valid_trades"] >= args.min_valid_trades]
        if len(live):
            best = live.loc[live["score"].idxmax()]
            if len(gdf) > len(live):
                logger.warning("[%s] %d/%d validation candidates had < %d trades "
                               "and were excluded from selection",
                               year, len(gdf) - len(live), len(gdf), args.min_valid_trades)
        else:
            logger.warning("[%s] no candidate reached %d trades; falling back to "
                           "the full grid", year, args.min_valid_trades)
            best = gdf.loc[gdf["score"].idxmax()]
        logger.info("[%s] VALID selected %s @ %.2f (score %+.3f)", year,
                    best["config"], best["threshold"], best["score"])

        cfg = configs[best["config"]]
        thr = float(best["threshold"])
        trades, curve, perf = run_backtest(te, p_up_te, thr, cfg, args, atr_ref, reg, True)
        _, _, perf0 = run_backtest(te, p_up_te, thr, cfg, args, atr_ref, reg, False)
        bh = buy_hold_year(df, int(year), args.fee_per_side)
        risk_on = 100.0 * np.mean([reg.get(pd.Timestamp(d), 1)
                                   for d in te["DateTime"].unique()])
        row = {"year": year, "config": best["config"], "threshold": thr,
               "train_rows": len(tr), "valid_rows": len(va), "test_rows": len(te),
               "sessions": perf["sessions"], "regime_riskon_pct": round(risk_on, 1),
               "dir_head_acc_pct": round(head, 2),
               "annualised_return_pct": perf["annualised_return_pct"],
               "cumulative_return_pct": perf["cumulative_return_pct"],
               "max_drawdown_pct": perf["max_drawdown_pct"],
               "sharpe": perf["sharpe"], "calmar": perf["calmar"],
               "profit_factor": perf["profit_factor"],
               "win_rate_pct": perf["win_rate_pct"],
               "num_trades": perf["num_trades"],
               "avg_holding_days": perf["avg_holding_days"],
               "total_fees": perf["total_fees"],
               "frictionless_return_pct": perf0["cumulative_return_pct"],
               "frictionless_maxdd_pct": perf0["max_drawdown_pct"],
               "frictionless_sharpe": perf0["sharpe"],
               "gap_fills": perf["gap_fills"], "gap_penalty_irt": perf["gap_penalty_irt"],
               "buy_hold_net_pct": bh.get("net_of_fees_pct"),
               "exit_reasons": json.dumps(perf["exit_reasons"])}
        rows.append(row)
        bh_rows.append({"year": year, "buy_hold_net_pct": bh.get("net_of_fees_pct"),
                        "buy_hold_gross_pct": bh.get("gross_equal_weight_pct"),
                        "median_symbol_pct": bh.get("median_symbol_pct")})
        logger.info("[%s] TEST  ret %+7.2f%% (frictionless %+7.2f%%) dd %7.2f%% "
                    "sharpe %5.2f calmar %5.2f PF %s fees %.0f gaps %d", year,
                    row["cumulative_return_pct"], row["frictionless_return_pct"],
                    row["max_drawdown_pct"], row["sharpe"], row["calmar"],
                    row["profit_factor"], row["total_fees"], row["gap_fills"])
        if args.save_trades:
            pd.DataFrame(trades).to_csv(Path(args.outdir) / f"trades_{year}.csv", index=False)
            curve.to_csv(Path(args.outdir) / f"equity_{year}.csv", index=False)

    agg = aggregate(rows)
    return {"walk_forward": rows, "buy_hold": bh_rows, "aggregate": agg,
            "regime_source": source, "regime_sources_available": sorted(regimes),
            "real_index_used": index_df is not None,
            "slippage_bps": args.slippage_bps, "gap_execution": True,
            "features": feats, "runtime_seconds": round(time.time() - t0, 1)}


def aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Pool the per-year results into a multi-year audit block."""
    if not rows:
        return {}
    eq, total_fees, trades = 1.0, 0.0, 0
    for r in rows:
        eq *= (1.0 + r["cumulative_return_pct"] / 100.0)
        total_fees += r["total_fees"]
        trades += r["num_trades"]
    cum = 100.0 * (eq - 1.0)
    yrs = sum(r["sessions"] for r in rows) / 252.0
    ann = 100.0 * (eq ** (1.0 / yrs) - 1.0) if yrs > 0 else 0.0
    gains = sum(r["profit_factor"] for r in rows) / len(rows)
    return {"years": len(rows), "cumulative_return_pct": round(cum, 3),
            "annualised_return_pct": round(ann, 3),
            "worst_year_dd_pct": round(min(r["max_drawdown_pct"] for r in rows), 3),
            "mean_year_dd_pct": round(float(np.mean([r["max_drawdown_pct"] for r in rows])), 3),
            "mean_sharpe": round(float(np.mean([r["sharpe"] for r in rows])), 3),
            "min_sharpe": round(float(min(r["sharpe"] for r in rows)), 3),
            "mean_calmar": round(float(np.mean([r["calmar"] for r in rows])), 3),
            "min_calmar": round(float(min(r["calmar"] for r in rows)), 3),
            "mean_profit_factor": round(float(gains), 3),
            "mean_win_rate_pct": round(float(np.mean([r["win_rate_pct"] for r in rows])), 3),
            "total_trades": int(trades), "total_fees": round(float(total_fees), 2),
            "total_gap_fills": int(sum(r["gap_fills"] for r in rows))}

def print_report(res: Dict[str, Any], args) -> None:
    wf = pd.DataFrame(res["walk_forward"])
    agg = res["aggregate"]
    print("\n" + "=" * 150)
    print("  PHASE 10 - WALK-FORWARD 2022-2025 (regime filter + stagnation exit,")
    print("             with slippage & gap-through-stop execution)")
    print("=" * 150)
    print(f"  Regime source : '{res['regime_source']}' "
          f"(available: {res['regime_sources_available']})")
    print(f"  REAL index    : {'YES' if res['real_index_used'] else 'NO - none is public (verified)'}")
    print(f"  Execution     : slippage {args.slippage_bps:.0f} bps per fill | "
          f"gap-through-stop execution ON | fee {100 * args.fee_per_side:.3f} %/side")

    print("-" * 150)
    print("  PER-YEAR WALK-FORWARD RESULTS (config+threshold chosen on that year's validation)")
    cols = ["year", "config", "threshold", "sessions", "regime_riskon_pct",
            "annualised_return_pct", "max_drawdown_pct", "sharpe", "calmar",
            "profit_factor", "win_rate_pct", "num_trades", "total_fees"]
    print(wf[[c for c in cols if c in wf.columns]].to_string(index=False))

    print("-" * 150)
    print("  EXECUTION FRICTION IMPACT + BUY & HOLD CONTEXT")
    cols2 = ["year", "frictionless_return_pct", "cumulative_return_pct",
             "frictionless_maxdd_pct", "max_drawdown_pct", "frictionless_sharpe",
             "sharpe", "gap_fills", "gap_penalty_irt", "buy_hold_net_pct"]
    print(wf[[c for c in cols2 if c in wf.columns]].to_string(index=False))
    if len(res["buy_hold"]):
        print()
        print(pd.DataFrame(res["buy_hold"]).to_string(index=False))

    print("-" * 150)
    print("  MULTI-YEAR AUDIT")
    print(f"    years                         : {agg['years']}")
    print(f"    cumulative return             : {agg['cumulative_return_pct']:+.3f} %")
    print(f"    ANNUALISED return             : {agg['annualised_return_pct']:+.3f} %")
    print(f"    worst-year max drawdown       : {agg['worst_year_dd_pct']:.3f} %")
    print(f"    mean-year max drawdown        : {agg['mean_year_dd_pct']:.3f} %")
    print(f"    mean Sharpe / min Sharpe      : {agg['mean_sharpe']:.3f} / {agg['min_sharpe']:.3f}")
    print(f"    mean Calmar / min Calmar      : {agg['mean_calmar']:.3f} / {agg['min_calmar']:.3f}")
    print(f"    mean profit factor            : {agg['mean_profit_factor']:.3f}")
    print(f"    mean win rate                 : {agg['mean_win_rate_pct']:.2f} %")
    print(f"    total trades / total fees     : {agg['total_trades']} / {agg['total_fees']:,.0f}")
    print(f"    total gap-through fills       : {agg['total_gap_fills']}")

    print("-" * 150)
    print("  MANDATE CHECK: Sharpe > 1.0 AND MaxDD < 10 % in EVERY window")
    sh_ok = (wf["sharpe"] > 1.0).all()
    dd_ok = (wf["max_drawdown_pct"] > -10.0).all()
    for r in wf.itertuples():
        s_ok, d_ok = r.sharpe > 1.0, r.max_drawdown_pct > -10.0
        print(f"    {int(r.year)}  sharpe {r.sharpe:6.3f} [{'PASS' if s_ok else 'FAIL'}]   "
              f"maxDD {r.max_drawdown_pct:7.2f} % [{'PASS' if d_ok else 'FAIL'}]   "
              f"-> {'BOTH PASS' if s_ok and d_ok else 'NOT MET'}")
    print(f"\n  OVERALL: Sharpe>1.0 {'PASS' if sh_ok else 'FAIL'} | "
          f"MaxDD<10 % {'PASS' if dd_ok else 'FAIL'} | "
          f"both {'PASS' if (sh_ok and dd_ok) else 'NOT MET'}")
    print("=" * 150 + "\n")


def build_arg_parser():
    ap = argparse.ArgumentParser(description="Phase 10 walk-forward + friction audit.")
    ap.add_argument("--dataset", default=str(DATASET))
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--index", default=str(DEFAULT_INDEX),
                    help="CSV date,close of the real index (optional)")
    ap.add_argument("--regime-source", default="ew20",
                    help="real_index | ew20 | median20 | sector | split_half_odd/even")
    ap.add_argument("--years", default="2022,2023,2024,2025")
    ap.add_argument("--valid-months", type=int, default=6)
    ap.add_argument("--thresholds", default="0.55,0.60,0.65,0.70")
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--slippage-bps", type=float, default=20.0,
                    help="adverse slippage per fill, in basis points")
    ap.add_argument("--fee-per-side", type=float, default=0.00625)
    ap.add_argument("--max-positions", type=int, default=5)
    ap.add_argument("--risk-fraction", type=float, default=0.8)
    ap.add_argument("--initial-equity", type=float, default=100000.0)
    ap.add_argument("--max-exposure", type=float, default=0.45)
    ap.add_argument("--sl-atr", type=float, default=1.5)
    ap.add_argument("--tp-atr", type=float, default=3.0)
    ap.add_argument("--tp-mode", default="trail")
    ap.add_argument("--trail-atr", type=float, default=2.0)
    ap.add_argument("--reversal-thr", type=float, default=0.50)
    ap.add_argument("--peak-score-thr", type=float, default=0.75)
    ap.add_argument("--peak-prox", type=float, default=0.02)
    ap.add_argument("--valley-boost", type=float, default=0.6)
    ap.add_argument("--stagnation-sessions", type=int, default=3)
    ap.add_argument("--stagnation-atr", type=float, default=1.0)
    ap.add_argument("--sma-win", type=int, default=20)
    ap.add_argument("--vol-win", type=int, default=20)
    ap.add_argument("--vol-q", type=float, default=0.80)
    ap.add_argument("--dd-penalty", type=float, default=2.0)
    ap.add_argument("--min-valid-trades", type=int, default=10,
                    help="validation candidates below this trade count are "
                         "ineligible, which blocks the do-nothing optimum")
    ap.add_argument("--zz-pct", type=float, default=0.06)
    ap.add_argument("--pivot-w", type=int, default=3)
    ap.add_argument("--atr-w", type=int, default=14)
    ap.add_argument("--sq-win", type=int, default=60)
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
    args.years = [int(y) for y in str(args.years).split(",") if y.strip()]
    args.thresholds = [float(t) for t in str(args.thresholds).split(",") if t.strip()]
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    res = run(args)
    pd.DataFrame(res["walk_forward"]).to_csv(outdir / "phase10_walkforward.csv", index=False)
    (outdir / "phase10_metrics.json").write_text(json.dumps(res, indent=2, default=str),
                                                 encoding="utf-8")
    print_report(res, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())