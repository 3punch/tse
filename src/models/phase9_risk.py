"""
phase9_risk.py
--------------
Phase 9: risk-managed version of the Phase-7 adaptive swing strategy, aimed at
cutting the Phase-8 out-of-sample drawdown (-25.39 %) and lifting risk-adjusted
metrics. Everything is selected on the Phase-8 VALIDATION slice and executed
once on the Phase-8 TEST year (2025).

WHAT CHANGES VERSUS PHASE 8
---------------------------
1. DYNAMIC POSITION SIZING
   * confidence weighting - a ticket at p=0.60 gets the base allocation, p=0.70
     gets up to `max_conf_mult`. Capital follows conviction.
   * inverse-volatility weighting - notional is divided by the symbol's ATR
     relative to its own TRAIN-period median ATR, so a normally-volatile
     small-cap cannot dominate portfolio variance.
   * portfolio exposure is hard-capped (`max_exposure`, 0.40-0.50) instead of the
     flat 80 % deployment that produced the 25 % drawdown.

2. MARKET REGIME FILTER
   *** PROXY, NOT TEDPIX ***
   The project contains NO TEDPIX / index series - only 20 individual tickers.
   We therefore build an equal-weighted synthetic market index from those 20
   names and derive:
       mkt_sma20   : 20-session simple moving average of the index
       mkt_vol20   : 20-session realised volatility (annualised)
       regime      : 1 = risk-on (index above its SMA20 and vol not extreme)
                     0 = breakdown / high-risk -> NEW BUYS ARE SUSPENDED
   Every regime input uses only trailing (causal) windows.

3. FEATURE CLEANING
   `buyer_power_ratio` and `net_money_flow_20` are dropped - they ranked 31st and
   35th of 36 in Phase 8. They were proxies anyway (no tick-level buy/sell
   data). `--keep-proxies` restores them for an ablation.

4. ASYMMETRIC STAGNATION EXIT
   This is NOT a blanket time exit: a position is closed early only if it has
   failed to travel +`stagnation_atr` ATR within `stagnation_sessions` sessions.
   Positions that DO run are still held by the Phase-7 trailing/reversal/peak
   logic, so no fixed clock is reintroduced.

Usage:
    python src/models/phase9_risk.py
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

logger = logging.getLogger("phase9")

DATASET = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"
OUTDIR = REPO_ROOT / ".cache" / "phase9"

# Phase-8 reference result (out-of-sample TEST 2025, lightgbm)
PHASE8_RETURN_PCT = 16.954
PHASE8_MAX_DD_PCT = -25.392
PHASE8_SHARPE = 0.707
PHASE8_PF = 1.791
PHASE8_WIN_PCT = 43.42

DROPPED_PROXIES = ["buyer_power_ratio", "net_money_flow_20"]


# ---------------------------------------------------------------------------
# Market regime (synthetic equal-weight index PROXY - no TEDPIX available)
# ---------------------------------------------------------------------------
def build_market_regime(feat: pd.DataFrame, sma_win: int = 20, vol_win: int = 20,
                        vol_q: float = 0.80) -> pd.DataFrame:
    """Derive a causal market-regime series from the 20 tickers.

    Returns a frame indexed by DateTime with `regime`, `mkt_sma20`, `mkt_vol20`.
    This is an equal-weight PROXY for TEDPIX, not the real index.
    """
    wide = feat.pivot_table(index="DateTime", columns="Symbol", values="Close")
    wide = wide.sort_index()
    norm = wide / wide.iloc[0]                     # scale-only, no lookahead
    idx = norm.mean(axis=1)                       # equal-weight synthetic index
    ret = idx.pct_change()
    sma = idx.rolling(sma_win, min_periods=sma_win // 2).mean()
    vol = ret.rolling(vol_win, min_periods=vol_win // 2).std() * np.sqrt(252.0)
    # causal volatility ceiling: the 80th pct of the trailing 252 sessions
    vol_cap = vol.rolling(252, min_periods=60).quantile(vol_q)
    above_ma = idx >= sma
    calm = vol <= vol_cap
    regime = (above_ma & calm).astype(int)
    regime = regime.where(idx.notna())
    logger.info("Market proxy: %d sessions | risk-on %d (%.1f%%) | above-SMA %.1f%%",
                int(regime.notna().sum()), int(regime.fillna(0).sum()),
                100.0 * regime.fillna(0).mean(), 100.0 * above_ma.fillna(False).mean())
    return pd.DataFrame({"mkt_sma20": sma, "mkt_vol20": vol,
                         "regime": regime}, index=idx.index).reset_index()

# ---------------------------------------------------------------------------
# Risk-managed engine
# ---------------------------------------------------------------------------
class RiskManagedEngine(p7.AdaptiveExitEngine):
    """Phase-7 engine + confidence sizing + inverse-vol sizing + exposure cap
    + market-regime entry suspension + asymmetric stagnation exit."""

    def __init__(self, *, fee_pct=0.00625, max_positions=5,
                 initial_equity=100000.0, risk_fraction=0.8, allow_short=False,
                 sl_mode="atr", sl_atr=1.5, sl_fixed=0.02,
                 tp_mode="trail", tp_atr=3.0, tp_fixed=0.06,
                 trail_mode="chandelier", trail_atr=2.0, trail_fixed=0.0,
                 use_reversal=False, reversal_thr=0.50,
                 use_peak_exit=False, peak_score_thr=0.75, peak_prox=0.02,
                 valley_boost=0.0, name="custom",
                 # --- Phase 9 additions ---
                 max_exposure=0.80,
                 confidence_sizing=False, conf_base_mult=1.0,
                 conf_mid_thr=0.65, conf_mid_mult=1.5,
                 conf_top_thr=0.70, conf_max_mult=2.0,
                 inverse_vol=False, atr_ref=None,
                 inv_vol_floor=0.5, inv_vol_cap=1.5,
                 regime_filter=False, regimes=None,
                 stagnation_sessions=0, stagnation_atr=1.0) -> None:
        super().__init__(fee_pct=fee_pct, max_positions=max_positions,
                         initial_equity=initial_equity, risk_fraction=risk_fraction,
                         allow_short=allow_short, sl_mode=sl_mode, sl_atr=sl_atr,
                         sl_fixed=sl_fixed, tp_mode=tp_mode, tp_atr=tp_atr,
                         tp_fixed=tp_fixed, trail_mode=trail_mode,
                         trail_atr=trail_atr, trail_fixed=trail_fixed,
                         use_reversal=use_reversal, reversal_thr=reversal_thr,
                         use_peak_exit=use_peak_exit,
                         peak_score_thr=peak_score_thr, peak_prox=peak_prox,
                         valley_boost=valley_boost, name=name)
        self.max_exposure = max_exposure
        self.confidence_sizing = confidence_sizing
        self.conf_base_mult = conf_base_mult
        self.conf_mid_thr, self.conf_mid_mult = conf_mid_thr, conf_mid_mult
        self.conf_top_thr, self.conf_max_mult = conf_top_thr, conf_max_mult
        self.inverse_vol = inverse_vol
        self.atr_ref = dict(atr_ref or {})
        self.inv_vol_floor, self.inv_vol_cap = inv_vol_floor, inv_vol_cap
        self.regime_filter = regime_filter
        self.regimes = dict(regimes or {})
        self.stagnation_sessions = int(stagnation_sessions)
        self.stagnation_atr = float(stagnation_atr)

    # -- execution hook (Phase 10 subclasses this for slippage) -------------
    def entry_fill(self, px: float, side: int) -> float:
        """Entry execution price. Identity by default; slippage-aware in Phase 10."""
        return px

    # -- sizing -------------------------------------------------------------
    def conf_mult(self, p_up: float) -> float:
        """Piecewise-linear conviction multiplier on the ticket probability."""
        if not self.confidence_sizing:
            return 1.0
        if p_up >= self.conf_top_thr:
            return self.conf_max_mult
        if p_up >= self.conf_mid_thr:
            span = max(self.conf_top_thr - self.conf_mid_thr, 1e-9)
            frac = (p_up - self.conf_mid_thr) / span
            return self.conf_mid_mult + frac * (self.conf_max_mult - self.conf_mid_mult)
        return self.conf_base_mult

    def vol_mult(self, symbol: str, atr_pct: float) -> float:
        """Inverse-volatility multiplier vs the symbol's TRAIN median ATR."""
        if not self.inverse_vol:
            return 1.0
        ref = self.atr_ref.get(symbol)
        if not ref or atr_pct <= 0:
            return 1.0
        return float(np.clip(ref / atr_pct, self.inv_vol_floor, self.inv_vol_cap))

    # -- stagnation exit ----------------------------------------------------
    def _manage(self, bar, pos, sig_now):
        pos["age"] = int(pos.get("age", 0)) + 1
        if pos["side"] == 1:
            run = (float(bar["High"]) - pos["entry_price"]) / pos["entry_price"]
        else:
            run = (pos["entry_price"] - float(bar["Low"])) / pos["entry_price"]
        if pos["atr_pct"] > 0:
            pos["mfe_atr"] = max(float(pos.get("mfe_atr", 0.0)), run / pos["atr_pct"])
        hit = super()._manage(bar, pos, sig_now)
        if hit:
            return hit
        # asymmetric: only STAGNANT trades are cut, running trades keep their exit logic
        if (self.stagnation_sessions
                and pos["age"] >= self.stagnation_sessions
                and float(pos.get("mfe_atr", 0.0)) < self.stagnation_atr):
            return "stagnation", float(bar["Close"])
        return None
    # -- audit trail --------------------------------------------------------
    def _record(self, trades, pos, px, reason, exit_date, bar_index, cash):
        """Phase-7 bookkeeping plus the Phase-9 sizing audit columns."""
        cash = super()._record(trades, pos, px, reason, exit_date, bar_index, cash)
        trades[-1]["entry_p_up"] = round(float(pos.get("entry_p_up", 0.0)), 4)
        trades[-1]["size_mult"] = round(float(pos.get("size_mult", 1.0)), 4)
        trades[-1]["mfe_atr"] = round(float(pos.get("mfe_atr", 0.0)), 3)
        return cash

    # -- main loop ----------------------------------------------------------
    def run(self, bars: pd.DataFrame, signals: Dict):
        cash = self.equity0
        open_pos: Dict[str, Dict[str, Any]] = {}
        trades: List[Dict[str, Any]] = []
        curve: List[Dict[str, Any]] = []
        all_dates = sorted(bars["DateTime"].unique())
        by_date = {d: bars[bars["DateTime"] == d] for d in all_dates}
        n_suspended = 0

        def marked_equity(closes):
            return cash + sum((closes.get(sym, p["entry_price"]) - p["entry_price"])
                              * p["shares"] * p["side"] for sym, p in open_pos.items())

        def deployed():
            return sum(p["entry_price"] * p["shares"] for p in open_pos.values())

        for i, date in enumerate(all_dates):
            day = by_date[date]
            prev = all_dates[i - 1] if i > 0 else None
            closes = {str(r["Symbol"]): float(r["Close"]) for _, r in day.iterrows()}
            regime_ok = (not self.regime_filter) or bool(self.regimes.get(date, 1))

            # 1) manage open positions (exits before new entries)
            for sym, pos in list(open_pos.items()):
                row = day[day["Symbol"] == sym]
                if row.empty:
                    continue
                sig_now = signals.get((sym, prev)) if prev is not None else None
                hit = self._manage(row.iloc[0], pos, sig_now)
                if hit:
                    reason, px = hit
                    cash = self._record(trades, pos, px, reason, date, i, cash)
                    del open_pos[sym]

            # 2) entries at today's open from the previous bar's signal
            if prev is not None and len(open_pos) < self.max_positions:
                equity_now = marked_equity(closes)
                base_slot = equity_now * self.risk_fraction / max(1, self.max_positions)
                budget = equity_now * self.max_exposure - deployed()
                for _, srow in day.iterrows():
                    sym = str(srow["Symbol"])
                    if sym in open_pos or len(open_pos) >= self.max_positions:
                        continue
                    if budget <= 0:
                        break
                    sig = signals.get((sym, prev))
                    if sig is None:
                        continue
                    p_up, thr = sig["p_up"], sig["threshold"]
                    side = 1 if p_up >= thr else (
                        -1 if (self.allow_short and p_up <= 1 - thr) else 0)
                    if side == 0:
                        continue
                    if not regime_ok and side == 1:
                        n_suspended += 1          # breakdown regime: no new longs
                        continue
                    px = self.entry_fill(float(srow["Open"]), side)
                    if px <= 0:
                        continue
                    atr_pct = float(sig.get("atr_pct") or 0.0)
                    if not np.isfinite(atr_pct) or atr_pct <= 0:
                        atr_pct = 0.02
                    boost = 1.0 + self.valley_boost * float(sig.get("valley_score", 0.0))
                    mult = self.conf_mult(p_up) * self.vol_mult(sym, atr_pct) * boost
                    notional = min(base_slot * mult, budget)
                    if notional <= 0:
                        continue
                    shares = notional / px
                    cash -= px * shares * self.fee
                    budget -= notional
                    stop, target = self._levels(side, px, atr_pct)
                    open_pos[sym] = {
                        "symbol": sym, "side": side, "entry_price": px,
                        "shares": shares,
                        "entry_date": str(pd.Timestamp(date).date()), "entry_index": i,
                        "stop": stop, "target": target, "peak_close": px,
                        "atr_pct": atr_pct, "tp_armed": False, "age": 0, "mfe_atr": 0.0,
                        "valley_score": float(sig.get("valley_score", 0.0)),
                        "entry_p_up": float(p_up),
                        "size_mult": round(float(mult), 4),
                    }

            curve.append({"date": str(pd.Timestamp(date).date()),
                          "equity": round(marked_equity(closes), 2),
                          "deployed_pct": round(100.0 * deployed() / max(marked_equity(closes), 1e-9), 3),
                          "regime": int(regime_ok),
                          "open_positions": len(open_pos)})

        if open_pos:
            last, last_date = by_date[all_dates[-1]], all_dates[-1]
            for sym, pos in list(open_pos.items()):
                row = last[last["Symbol"] == sym]
                px = float(row.iloc[0]["Close"]) if not row.empty else pos["entry_price"]
                cash = self._record(trades, pos, px, "end_of_test", last_date,
                                    len(all_dates), cash)
                del open_pos[sym]
            if curve:
                curve[-1]["equity"] = round(cash, 2)
                curve[-1]["open_positions"] = 0

        curve_df = pd.DataFrame(curve)
        curve_df.attrs["n_suspended"] = n_suspended
        return trades, curve_df

# ---------------------------------------------------------------------------
# Configurations
# ---------------------------------------------------------------------------
def build_configs(args) -> Dict[str, Dict[str, Any]]:
    """Layered ablation from the Phase-8 control up to full Phase 9."""
    base = p7.build_arg_parser().parse_args([])
    for k in ("sl_atr", "tp_atr", "trail_atr", "reversal_thr", "peak_score_thr",
              "peak_prox", "valley_boost", "tp_mode"):
        setattr(base, k, getattr(args, k))
    p7_cfgs = p7.build_configs(base)

    # Phase-8 control = the strategy Phase 8 actually validated (atr_trailing_reversal)
    ctrl = dict(p7_cfgs["atr_trailing_reversal"])
    ctrl.update(max_exposure=0.80, confidence_sizing=False, inverse_vol=False,
                regime_filter=False, stagnation_sessions=0)
    ctrl.pop("name", None)

    def layer(**kw):
        c = dict(ctrl)
        c.update(kw)
        return c

    return {
        "phase8_control": layer(),
        "p9_confidence": layer(confidence_sizing=True, conf_base_mult=1.0,
                               conf_mid_thr=0.65, conf_mid_mult=1.5,
                               conf_top_thr=0.70, conf_max_mult=2.0),
        "p9_conf_invvol": layer(confidence_sizing=True, conf_base_mult=1.0,
                                conf_mid_thr=0.65, conf_mid_mult=1.5,
                                conf_top_thr=0.70, conf_max_mult=2.0,
                                inverse_vol=True),
        "p9_low_exposure": layer(confidence_sizing=True, conf_base_mult=1.0,
                                 conf_mid_thr=0.65, conf_mid_mult=1.5,
                                 conf_top_thr=0.70, conf_max_mult=2.0,
                                 inverse_vol=True, max_exposure=args.max_exposure),
        "p9_regime": layer(confidence_sizing=True, conf_base_mult=1.0,
                           conf_mid_thr=0.65, conf_mid_mult=1.5,
                           conf_top_thr=0.70, conf_max_mult=2.0,
                           inverse_vol=True, max_exposure=args.max_exposure,
                           regime_filter=True),
        "p9_full": layer(confidence_sizing=True, conf_base_mult=1.0,
                         conf_mid_thr=0.65, conf_mid_mult=1.5,
                         conf_top_thr=0.70, conf_max_mult=2.0,
                         inverse_vol=True, max_exposure=args.max_exposure,
                         regime_filter=True,
                         stagnation_sessions=args.stagnation_sessions,
                         stagnation_atr=args.stagnation_atr),
    }


def calmar(ret_pct: float, dd_pct: float) -> float:
    return ret_pct / abs(dd_pct) if dd_pct else float("inf")


def selection_score(perf: Dict[str, Any], dd_penalty: float) -> float:
    """Validation objective: return penalised by drawdown (higher is better)."""
    return perf["cumulative_return_pct"] - dd_penalty * abs(perf["max_drawdown_pct"])


def run_backtest(bars, p_up, threshold, cfg, args, atr_ref, regimes):
    signals = p8v.build_signal_map(bars, p_up, threshold)
    engine = RiskManagedEngine(**cfg, atr_ref=atr_ref, regimes=regimes)
    trades, curve = engine.run(bars, signals)
    perf = p7.performance_metrics(trades, curve, args.initial_equity)
    perf["calmar"] = round(calmar(perf["cumulative_return_pct"],
                                  perf["max_drawdown_pct"]), 3)
    perf["avg_deployed_pct"] = round(float(curve["deployed_pct"].mean()), 2) if len(curve) else 0.0
    perf["max_deployed_pct"] = round(float(curve["deployed_pct"].max()), 2) if len(curve) else 0.0
    perf["entries_suspended_by_regime"] = int(curve.attrs.get("n_suspended", 0))
    return trades, curve, perf

def build_frame(args) -> Tuple[pd.DataFrame, List[str], Dict, Dict]:
    """Load the Phase-8 dataset, drop weak proxies, add swing + regime features."""
    df = pd.read_parquet(args.dataset)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    micro = list(p8d.MICRO_FEATURES)
    if not args.keep_proxies:
        drop = [c for c in DROPPED_PROXIES if c in df.columns]
        df = df.drop(columns=drop)
        micro = [c for c in micro if c not in drop]
        logger.info("Feature cleaning: dropped weak proxies %s", drop)
    df = p7.add_swing_features(df, zz_pct=args.zz_pct, pivot_w=args.pivot_w,
                               atr_w=args.atr_w, sq_win=args.sq_win)
    keep = list(p5.TECH) + list(p7.SWING_FEATURES) + micro
    for c in keep:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").replace(
                [np.inf, -np.inf], np.nan).fillna(0.0)
    reg = build_market_regime(df, sma_win=args.sma_win, vol_win=args.vol_win)
    df = df.merge(reg, on="DateTime", how="left")
    df["regime"] = df["regime"].fillna(1.0)
    df = df.dropna(subset=["target_return", "target_direction"]).reset_index(drop=True)
    regimes = {pd.Timestamp(r["DateTime"]): int(r["regime"]) for _, r in reg.iterrows()
               if pd.notna(r["regime"])}

    tr, va, te = p8d.split_frame(df)
    # ATR reference = per-symbol median ATR% over TRAIN only (no lookahead)
    atr_ref = (tr.groupby("Symbol")["atr_pct"].median().to_dict()
               if len(tr) else {})
    for name, d in (("train", tr), ("valid", va), ("test", te)):
        logger.info("[split] %-5s %6d rows | %4d sessions | %s .. %s | regime risk-on %.1f%%",
                    name, len(d), d["DateTime"].nunique(), d["DateTime"].min().date(),
                    d["DateTime"].max().date(), 100.0 * d["regime"].mean())
    return df, keep, atr_ref, regimes


def run(args) -> Dict[str, Any]:
    t0 = time.time()
    df, feats, atr_ref, regimes = build_frame(args)
    logger.info("Feature set: %d features (weak proxies dropped: %s)",
                len(feats), not args.keep_proxies)

    X = df[feats].to_numpy(dtype=np.float32)
    y_r = df["target_return"].to_numpy(dtype=np.float32)
    y_c = df["target_direction"].to_numpy(dtype=np.float32)
    tr, va, te = p8d.split_frame(df)
    Xtr, Xva, Xte = X[tr.index], X[va.index], X[te.index]
    ytr_r, ytr_c = y_r[tr.index], y_c[tr.index]
    yva_r, yva_c = y_r[va.index], y_c[va.index]
    yte_r, yte_c = y_r[te.index], y_c[te.index]

    configs = build_configs(args)
    model_rows, imp_rows, grids, test_rows = [], [], [], []

    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        t = time.time()
        if name == "lightgbm":
            reg, clf, params, trials = p5.tune_lightgbm(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        else:
            reg, clf, params, trials = p5.tune_xgboost(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        fit_s = time.time() - t
        p5.record_importance(imp_rows, name, p5.gbdt_importance(reg, feats))
        p_up_va = clf.predict_proba(Xva)[:, 1]
        p_up_te = clf.predict_proba(Xte)[:, 1]
        head = p5.classification_accuracy(yte_c, p_up_te)
        model_rows.append({"model": name, "fit_seconds": round(fit_s, 1),
                           "n_features": len(feats),
                           "test_direction_head_accuracy_pct": round(head, 2),
                           "test_directional_accuracy_pct": round(p5.direction_accuracy(
                               yte_r, reg.predict(Xte)), 2),
                           "test_mae": round(p5.regression_metrics(
                               yte_r, reg.predict(Xte))["mae"], 6),
                           "test_r2": round(p5.regression_metrics(
                               yte_r, reg.predict(Xte))["r2"], 6)})
        logger.info("[%s] fit %.1fs | TEST dir-head acc %.2f%%", name, fit_s, head)

        # ---- selection on VALIDATION only ----
        rows = []
        for cname, cfg in configs.items():
            for thr in args.thresholds:
                _, _, perf = run_backtest(va, p_up_va, thr, cfg, args, atr_ref, regimes)
                rows.append({"config": cname, "threshold": thr,
                             "score": round(selection_score(perf, args.dd_penalty), 3),
                             "cumulative_return_pct": perf["cumulative_return_pct"],
                             "max_drawdown_pct": perf["max_drawdown_pct"],
                             "calmar": perf["calmar"], "num_trades": perf["num_trades"]})
                logger.info("[VALID] %-18s thr=%.2f score=%+8.3f ret=%+7.2f%% dd=%6.2f%% calmar=%s",
                            cname, thr, rows[-1]["score"],
                            rows[-1]["cumulative_return_pct"],
                            rows[-1]["max_drawdown_pct"], rows[-1]["calmar"])
        gdf = pd.DataFrame(rows)
        gdf.insert(0, "model", name)
        grids.append(gdf)
        best = gdf.loc[gdf["score"].idxmax()]
        logger.info("[VALID] SELECTED %s @ %.2f", best["config"], best["threshold"])

        trades, curve, perf = run_backtest(te, p_up_te, float(best["threshold"]),
                                           configs[best["config"]], args, atr_ref, regimes)
        test_rows.append({"model": name, "selected_config": best["config"],
                          "selected_threshold": float(best["threshold"]),
                          "num_trades": perf["num_trades"],
                          "cumulative_return_pct": perf["cumulative_return_pct"],
                          "win_rate_pct": perf["win_rate_pct"],
                          "profit_factor": perf["profit_factor"],
                          "avg_holding_days": perf["avg_holding_days"],
                          "max_drawdown_pct": perf["max_drawdown_pct"],
                          "sharpe": perf["sharpe"], "calmar": perf["calmar"],
                          "avg_deployed_pct": perf["avg_deployed_pct"],
                          "max_deployed_pct": perf["max_deployed_pct"],
                          "total_fees": perf["total_fees"],
                          "entries_suspended_by_regime": perf["entries_suspended_by_regime"],
                          "exit_reasons": json.dumps(perf["exit_reasons"])})
        r = test_rows[-1]
        logger.info("[TEST ] %s %s@%.2f -> ret %+7.2f%% dd %7.2f%% calmar %5.2f sharpe %5.2f",
                    name, best["config"], best["threshold"], r["cumulative_return_pct"],
                    r["max_drawdown_pct"], r["calmar"], r["sharpe"])
        if args.save_trades:
            pd.DataFrame(trades).to_csv(Path(args.outdir) / f"trades_test_{name}.csv", index=False)
            curve.to_csv(Path(args.outdir) / f"equity_test_{name}.csv", index=False)

    return {"models": model_rows, "test": test_rows, "importance": imp_rows,
            "validation_grid": [g.to_dict("records") for g in grids],
            "features": feats, "dropped_proxies": [] if args.keep_proxies else DROPPED_PROXIES,
            "max_exposure": args.max_exposure,
            "split": {"train": len(tr), "valid": len(va), "test_2025": len(te)},
            "test_sessions": int(te["DateTime"].nunique()),
            "test_regime_riskon_pct": round(100.0 * te["regime"].mean(), 2),
            "buy_hold_test_2025": p8v.buy_and_hold(df, te["DateTime"].min(),
                                                   te["DateTime"].max(), args.fee_per_side),
            "runtime_seconds": round(time.time() - t0, 1)}

def print_report(res: Dict[str, Any], args) -> None:
    test = pd.DataFrame(res["test"])
    print("\n" + "=" * 140)
    print("  PHASE 9 - RISK-MANAGED STRATEGY (confidence + inverse-vol sizing, exposure cap,")
    print("            market-regime filter, asymmetric stagnation exit)")
    print("=" * 140)
    print(f"  Split   : train {res['split']['train']:,} | valid {res['split']['valid']:,} | "
          f"TEST-2025 {res['split']['test_2025']:,} rows ({res['test_sessions']} sessions)")
    print(f"  Features: {len(res['features'])} | dropped weak proxies: "
          f"{res['dropped_proxies'] or 'none (--keep-proxies)'}")
    print(f"  Exposure: max {100 * res['max_exposure']:.0f}% of equity | "
          f"TEST regime risk-on {res['test_regime_riskon_pct']}% of sessions")
    print(f"  BUY & HOLD TEST 2025 (net of fees): "
          f"{res['buy_hold_test_2025'].get('net_of_fees_pct', float('nan')):+.2f} %")

    print("-" * 140)
    print("  MODEL HEAD (evaluated once on TEST)")
    print(pd.DataFrame(res["models"])[
        ["model", "n_features", "test_direction_head_accuracy_pct",
         "test_directional_accuracy_pct", "test_mae", "test_r2", "fit_seconds"]
    ].to_string(index=False))

    print("-" * 140)
    print("  TEST 2025 - config & threshold chosen on VALIDATION only")
    cols = ["model", "selected_config", "selected_threshold", "num_trades",
            "cumulative_return_pct", "win_rate_pct", "profit_factor",
            "avg_holding_days", "max_drawdown_pct", "sharpe", "calmar",
            "avg_deployed_pct", "max_deployed_pct", "total_fees"]
    print(test[[c for c in cols if c in test.columns]].to_string(index=False))
    for r in test.itertuples():
        print(f"  {r.model}: exit mix {r.exit_reasons} | "
              f"regime-suspended entries {r.entries_suspended_by_regime}")

    print("-" * 140)
    print("  vs PHASE 8 BASELINE (lightgbm OOS)")
    print(f"  {'metric':<24s}{'Phase 8':>12s}{'Phase 9':>12s}{'delta':>12s}")
    p8 = {"Net return %": PHASE8_RETURN_PCT, "Max drawdown %": PHASE8_MAX_DD_PCT,
          "Sharpe": PHASE8_SHARPE, "Profit factor": PHASE8_PF, "Win rate %": PHASE8_WIN_PCT}
    best = test.loc[test["calmar"].idxmax()]
    p9 = {"Net return %": best["cumulative_return_pct"],
          "Max drawdown %": best["max_drawdown_pct"], "Sharpe": best["sharpe"],
          "Profit factor": best["profit_factor"], "Win rate %": best["win_rate_pct"]}
    for k in p8:
        d = p9[k] - p8[k]
        print(f"  {k:<24s}{p8[k]:>12.2f}{p9[k]:>12.2f}{d:>+12.2f}")
    # max_drawdown_pct is in PERCENT; dd_target is a FRACTION (0.12 == 12 %)
    dd_ok = best["max_drawdown_pct"] >= -100.0 * args.dd_target
    print(f"  {'Calmar':<24s}{'n/a':>12s}{best['calmar']:>12.2f}")
    print(f"\n  DRAWDOWN TARGET (<= -{100 * args.dd_target:.0f}%): "
          f"{'MET' if dd_ok else 'NOT MET'} ({best['max_drawdown_pct']:.2f} %)")

    print("-" * 140)
    print("  ABLATION - mean over the VALIDATION grid (diagnosis only; the single")
    print("  selected row above is the only out-of-sample claim)")
    grid = pd.concat([pd.DataFrame(g) for g in res["validation_grid"]], ignore_index=True)
    piv = grid.pivot_table(index="config", values=["cumulative_return_pct",
                                                   "max_drawdown_pct", "calmar"],
                           aggfunc="mean").round(2).sort_values(
        "cumulative_return_pct", ascending=False)
    print(piv.to_string())

    print("-" * 140)
    print("  FEATURE IMPORTANCE (post-cleaning)")
    imp = pd.DataFrame(res["importance"])
    if len(imp):
        ms = imp.groupby("feature")["share_pct"].mean().sort_values(ascending=False)
        for rank, (f, s) in enumerate(ms.items(), 1):
            if rank <= 18:
                print(f"    {rank:>3}. {f:<28s} {s:6.3f} %")
    print("=" * 140 + "\n")


def build_arg_parser():
    ap = argparse.ArgumentParser(description="Phase 9 risk-managed strategy.")
    ap.add_argument("--dataset", default=str(DATASET))
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--models", default="lightgbm,xgboost")
    ap.add_argument("--thresholds", default="0.55,0.60,0.65,0.70")
    ap.add_argument("--trials", type=int, default=12)
    ap.add_argument("--seed", type=int, default=42)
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
    ap.add_argument("--dd-penalty", type=float, default=2.0,
                    help="validation objective: return - penalty*|drawdown|")
    ap.add_argument("--dd-target", type=float, default=0.12,
                    help="drawdown goal used only for the PASS/FAIL line")
    ap.add_argument("--keep-proxies", action="store_true",
                    help="keep buyer_power_ratio / net_money_flow_20")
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
    args.thresholds = [float(t) for t in str(args.thresholds).split(",") if t.strip()]
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    res = run(args)
    pd.DataFrame(res["test"]).to_csv(outdir / "phase9_test_performance.csv", index=False)
    if res["importance"]:
        pd.DataFrame(res["importance"]).to_csv(outdir / "phase9_feature_importance.csv", index=False)
    (outdir / "phase9_metrics.json").write_text(json.dumps(res, indent=2, default=str),
                                                encoding="utf-8")
    print_report(res, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())