"""
phase11_swing.py
----------------
Phase 11: pivot from micro-fluctuation trading to HIGH-YIELD SWING / BREAKOUT
capture, with defensive asset allocation in bear regimes, audited 2022-2025
against REAL Iranian inflation.

WHY THE PIVOT
-------------
Phase 10 established the core problem honestly:
  * annualised net return +4.7 %  vs  Iranian CPI +40.6 %/yr over 2022-2025
  * directional accuracy 48.9-52.8 % -- no edge outside 2025
  * the old next-day target trained the model on 0.3 % moves that cannot cover
    a 1.25 % round-trip fee. It was structurally incapable of the mandate.

WHAT CHANGES
------------
1. TARGET: next-session direction  ->  forward SWING EXPANSION over a 10-session
   horizon. Labels are built from the true forward path:
       fwd_mfe_H   = max(High, next H) / Close - 1     (technical expansion)
       fwd_mae_H   = min(Low , next H) / Close - 1
       fwd_ret_H   = Close.shift(-H)/Close - 1
       target_swing= 1 if fwd_mfe_H >= +15 %           (the "major move" label)
       target_rr   = fwd_mfe_H / (|fwd_mae_H| + 1 %)   (reward/risk regression)
   The classifier is therefore trained to spot SETUPS THAT CAN EXPAND, not to
   guess tomorrow's tick.

2. BREAKOUT FEATURES: Donchian 20/55, breakout flags, ATR-normalised breakout,
   52-week-high proximity, volume confirmation, ADX, squeeze-and-pop.

3. DEFENSIVE ROTATION: in a bear regime the book is not left in rial cash - it is
   rotated into a gold/cash proxy that compounds at `--defensive-yield`.
   IMPORTANT: no real Iranian gold price series is obtainable (verified in
   Phases 8 and 10), so that yield is a SCENARIO PARAMETER, not measured data.
   `--defensive-yield 0` = pure cash floor; the CPI-matched case is reported
   explicitly and labelled as an assumption.

4. LETHAL-COST DISCIPLINE: 20 bps slippage per fill, gap-through-stop execution
   and 0.625 %/side fees are ALWAYS on, as in Phase 10.

5. BENCHMARK: World Bank Iran CPI (FP.CPI.TOTL.ZG) is REAL and embedded below.
   USD/IRT daily is still unobtainable, so inflation - not USD - is the primary
   hurdle, with a USD sensitivity band reported alongside.

Usage:
    python src/models/phase11_swing.py --defensive-yield 0.4059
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
from sklearn.metrics import roc_auc_score

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT / "src" / "models"), str(REPO_ROOT / "src" / "data_processing")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import phase5_benchmark_1h as p5  # noqa: E402
import phase7_swing_strategy as p7  # noqa: E402
import phase8_dataset as p8d  # noqa: E402
import phase8_validate as p8v  # noqa: E402
import phase9_risk as p9  # noqa: E402
import phase10_walkforward as p10  # noqa: E402

logger = logging.getLogger("phase11")

DATASET = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"
OUTDIR = REPO_ROOT / ".cache" / "phase11"

# REAL DATA - World Bank, Iran, "Inflation, consumer prices (annual %)",
# indicator FP.CPI.TOTL.ZG, last updated 2026-07-13.
# https://api.worldbank.org/v2/country/IRN/indicator/FP.CPI.TOTL.ZG
IRAN_CPI = {2020: 30.59, 2021: 43.39, 2022: 43.49, 2023: 44.58, 2024: 32.46,
            2025: 42.17}

SWING_FEATURES = ["donchian_high_20", "donchian_low_20", "donchian_high_55",
                  "donchian_low_55", "breakout_up_20", "breakout_dn_20",
                  "atr_norm_breakout", "dist_to_52w_high", "volume_confirm",
                  "adx_14", "squeeze_pop", "days_since_52w_high"]
SWING_LABEL = "target_swing"
SWING_TARGET = "target_rr"


def cpi_annualised(years: List[int]) -> float:
    """Compound REAL Iran CPI over the given years -> annualised hurdle."""
    c = 1.0
    for y in years:
        c *= (1.0 + IRAN_CPI[y] / 100.0)
    return ((c ** (1.0 / len(years))) - 1.0) * 100.0


def cpi_cumulative(years: List[int]) -> float:
    c = 1.0
    for y in years:
        c *= (1.0 + IRAN_CPI[y] / 100.0)
    return (c - 1.0) * 100.0

# ---------------------------------------------------------------------------
# Breakout features + swing (forward-expansion) targets
# ---------------------------------------------------------------------------
def _adx(high, low, close, win: int = 14):
    up = high.diff()
    dn = -low.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.nanmax(np.vstack([high - low, np.abs(high - close.shift(1)),
                              np.abs(low - close.shift(1))]), axis=0)
    atr = pd.Series(tr).ewm(alpha=1.0 / win, adjust=False).mean()
    pdi = 100.0 * pd.Series(plus_dm).ewm(alpha=1.0 / win, adjust=False).mean() / atr.replace(0, np.nan)
    mdi = 100.0 * pd.Series(minus_dm).ewm(alpha=1.0 / win, adjust=False).mean() / atr.replace(0, np.nan)
    dx = 100.0 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1.0 / win, adjust=False).mean().to_numpy()


def add_swing_block(df: pd.DataFrame, horizon: int, mfe_thr: float = 0.15) -> pd.DataFrame:
    """Attach breakout features AND forward-expansion swing labels per symbol."""
    out = []
    for _, g in df.groupby("Symbol", sort=False):
        g = g.sort_values("DateTime").copy()
        h, l, c, v = (g["High"].astype(float), g["Low"].astype(float),
                      g["Close"].astype(float), g["Volume"].astype(float))
        atr = g["atr_14"].astype(float)

        g["donchian_high_20"] = h.rolling(20).max().shift(1)
        g["donchian_low_20"] = l.rolling(20).min().shift(1)
        g["donchian_high_55"] = h.rolling(55).max().shift(1)
        g["donchian_low_55"] = l.rolling(55).min().shift(1)
        g["breakout_up_20"] = (c > g["donchian_high_20"]).astype(float)
        g["breakout_dn_20"] = (c < g["donchian_low_20"]).astype(float)
        g["atr_norm_breakout"] = (c - g["donchian_high_20"]) / atr.replace(0, np.nan)
        g["dist_to_52w_high"] = (h.rolling(240).max() - c) / c.replace(0, np.nan)
        g["volume_confirm"] = v / v.rolling(20).mean().replace(0, np.nan)
        g["adx_14"] = _adx(h, l, c)
        g["squeeze_pop"] = ((g["bb_squeeze"] < 1)
                            & (c > g["donchian_high_20"]).astype(float)).astype(float)
        g["days_since_52w_high"] = (c >= h.rolling(240).max()).astype(int) \
            .rolling(20).max().fillna(0.0)

        # ---- forward expansion labels over `horizon` sessions ----
        fwd_h = h.shift(-1).rolling(horizon).max().shift(1 - horizon)
        fwd_l = l.shift(-1).rolling(horizon).min().shift(1 - horizon)
        fwd_c = c.shift(-horizon)
        g["fwd_mfe"] = fwd_h / c - 1.0
        g["fwd_mae"] = fwd_l / c - 1.0
        g["fwd_ret"] = fwd_c / c - 1.0
        g[SWING_LABEL] = (g["fwd_mfe"] >= mfe_thr).astype(float)
        g[SWING_TARGET] = (g["fwd_mfe"] / (g["fwd_mae"].abs() + 0.01)).clip(-5.0, 10.0)
        g.loc[g["fwd_mfe"].isna(), [SWING_LABEL, SWING_TARGET]] = np.nan
        out.append(g)

    res = pd.concat(out, ignore_index=True)
    res[SWING_FEATURES] = (res[SWING_FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0.0))
    return res.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)

# ---------------------------------------------------------------------------
# Defensive-rotation swing engine (inherits Phase-10 friction handling)
# ---------------------------------------------------------------------------
class DefensiveSwingEngine(p10.ExecutionEngine):
    """Swing engine that rotates the book into a gold/cash proxy in bear regimes.

    `defensive_yield` is a SCENARIO PARAMETER (annualised, IRT). No real Iranian
    gold series is obtainable, so this is an explicit assumption, not data.
    Set it to 0 for a pure-cash floor.
    """

    def __init__(self, *, defensive_yield: float = 0.0, reversal_frac: float = 0.60, **kw):
        super().__init__(**kw)
        self.daily_defensive = ((1.0 + defensive_yield / 100.0) ** (1.0 / 252.0)
                                - 1.0) if defensive_yield else 0.0
        self.defensive_yield = defensive_yield
        self.sessions_defensive = 0
        self.reversal_frac = float(reversal_frac)

    def _manage(self, bar, pos, sig_now):
        """Phase-7 exits, but the reversal cut-off is RELATIVE to the entry cut-off.

        The inherited logic compares p_up against an absolute `reversal_thr`. With
        the Phase-11 swing model the label base rate is ~12 %, so p_up lives in a
        narrow low band and an absolute cut-off (e.g. 0.35) liquidates every
        profitable position on the very next bar. That is what produced 3.7-session
        holds and 160/218 reversal exits in the first smoke test. Scaling the
        cut-off to `reversal_frac * entry_threshold` keeps the exit meaningful:
        the position is abandoned only when conviction collapses *relative to what
        it took to enter*, which is what lets a swing run for 5-15 sessions.
        """
        if self.use_reversal and sig_now is not None:
            thr = float(sig_now.get("threshold", 0.5) or 0.5)
            keep, self.reversal_thr = self.reversal_thr, self.reversal_frac * thr
            try:
                return super()._manage(bar, pos, sig_now)
            finally:
                self.reversal_thr = keep
        return super()._manage(bar, pos, sig_now)

    def run(self, bars: pd.DataFrame, signals: Dict):
        cash = self.equity0
        open_pos: Dict[str, Dict[str, Any]] = {}
        trades: List[Dict[str, Any]] = []
        curve: List[Dict[str, Any]] = []
        all_dates = sorted(bars["DateTime"].unique())
        by_date = {d: bars[bars["DateTime"] == d] for d in all_dates}

        def marked(closes):
            return cash + sum((closes.get(s, p["entry_price"]) - p["entry_price"])
                              * p["shares"] * p["side"] for s, p in open_pos.items())

        for i, date in enumerate(all_dates):
            day = by_date[date]
            prev = all_dates[i - 1] if i > 0 else None
            closes = {str(r["Symbol"]): float(r["Close"]) for _, r in day.iterrows()}
            regime_on = bool(self.regimes.get(date, 1))

            # 1) manage open positions first (winners keep running)
            for sym, pos in list(open_pos.items()):
                row = day[day["Symbol"] == sym]
                if row.empty:
                    continue
                sig = signals.get((sym, prev)) if prev is not None else None
                hit = self._manage(row.iloc[0], pos, sig)
                if hit:
                    reason, px = hit
                    cash = self._record(trades, pos, px, reason, date, i, cash)
                    del open_pos[sym]

            # 2) DEFENSIVE ROTATION: in a bear regime the book is not left in dead
            #    rial cash. Applied to CASH whenever the regime is off (not only to
            #    fully-flat sessions), so that unallocated capital - which is most of
            #    the book once entries are suspended - still earns the proxy yield
            #    instead of losing value against inflation. Winners already open are
            #    left to run to their own exits.
            if not regime_on and self.daily_defensive and cash > 0:
                cash *= (1.0 + self.daily_defensive)
                self.sessions_defensive += 1

            # 3) entries only when the regime is risk-on
            if prev is not None and regime_on and len(open_pos) < self.max_positions:
                eq = marked(closes)
                base_slot = eq * self.risk_fraction / max(1, self.max_positions)
                deployed = sum(p["entry_price"] * p["shares"] for p in open_pos.values())
                budget = eq * self.max_exposure - deployed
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
                    if p_up < thr:
                        continue
                    px = self.entry_fill(float(srow["Open"]), 1)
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
                    stop, target = self._levels(1, px, atr_pct)
                    open_pos[sym] = {
                        "symbol": sym, "side": 1, "entry_price": px, "shares": shares,
                        "entry_date": str(pd.Timestamp(date).date()), "entry_index": i,
                        "stop": stop, "target": target, "peak_close": px,
                        "atr_pct": atr_pct, "tp_armed": False, "age": 0, "mfe_atr": 0.0,
                        "valley_score": float(sig.get("valley_score", 0.0)),
                        "entry_p_up": float(p_up), "size_mult": round(float(mult), 4)}

            curve.append({"date": str(pd.Timestamp(date).date()),
                          "equity": round(marked(closes), 2),
                          "deployed_pct": round(100.0 * sum(
                              p["entry_price"] * p["shares"] for p in open_pos.values())
                              / max(marked(closes), 1e-9), 3),
                          "regime": int(regime_on),
                          "open_positions": len(open_pos)})

        if open_pos:
            last, ld = by_date[all_dates[-1]], all_dates[-1]
            for sym, pos in list(open_pos.items()):
                row = last[last["Symbol"] == sym]
                px = float(row.iloc[0]["Close"]) if not row.empty else pos["entry_price"]
                cash = self._record(trades, pos, px, "end_of_test", ld, len(all_dates), cash)
                del open_pos[sym]
            if curve:
                curve[-1]["equity"] = round(cash, 2)
                curve[-1]["open_positions"] = 0

        cd = pd.DataFrame(curve)
        cd.attrs["sessions_defensive"] = self.sessions_defensive
        return trades, cd

def build_configs(args) -> Dict[str, Dict[str, Any]]:
    """Swing configurations: winners run, losers are cut fast."""
    common = dict(fee_pct=args.fee_per_side, max_positions=args.max_positions,
                  initial_equity=args.initial_equity, risk_fraction=args.risk_fraction,
                  allow_short=False, max_exposure=args.max_exposure,
                  confidence_sizing=True, conf_base_mult=1.0, conf_mid_thr=0.60,
                  conf_mid_mult=1.6, conf_top_thr=0.75, conf_max_mult=2.2,
                  inverse_vol=True, inv_vol_floor=0.5, inv_vol_cap=1.5,
                  regime_filter=True, valley_boost=0.0)
    return {
        # cut losers hard, let winners run on a wide Chandelier trail, no hard TP
        "swing_trail": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                            tp_mode="trail", tp_atr=args.tp_atr,
                            trail_mode="chandelier", trail_atr=args.trail_atr,
                            use_reversal=True, reversal_thr=args.reversal_thr,
                            stagnation_sessions=args.stag_sessions,
                            stagnation_atr=1.0),
        # same but the stagnation cut fires sooner (capital efficiency)
        "swing_fast_cut": dict(common, sl_mode="atr", sl_atr=args.sl_atr * 0.8,
                               tp_mode="trail", tp_atr=args.tp_atr,
                               trail_mode="chandelier", trail_atr=args.trail_atr,
                               use_reversal=True, reversal_thr=args.reversal_thr,
                               stagnation_sessions=max(3, args.stag_sessions - 2),
                               stagnation_atr=0.8),
        # very wide trail: maximum expansion capture
        "swing_max_run": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                              tp_mode="trail", tp_atr=args.tp_atr * 1.5,
                              trail_mode="chandelier", trail_atr=args.trail_atr * 1.5,
                              use_reversal=True, reversal_thr=args.reversal_thr,
                              stagnation_sessions=args.stag_sessions * 2,
                              stagnation_atr=1.5),
    }


def run_backtest(bars, p_up, threshold, cfg, args, atr_ref, regimes, friction=True):
    signals = p8v.build_signal_map(bars, p_up, threshold)
    eng = DefensiveSwingEngine(defensive_yield=args.defensive_yield,
                               reversal_frac=args.reversal_frac,
                               slippage_bps=args.slippage_bps if friction else 0.0,
                               gap_execution=friction, atr_ref=atr_ref,
                               regimes=regimes, **cfg)
    trades, curve = eng.run(bars, signals)
    perf = p7.performance_metrics(trades, curve, args.initial_equity)
    perf["calmar"] = round(p9.calmar(perf["cumulative_return_pct"],
                                     perf["max_drawdown_pct"]), 3)
    perf["gap_fills"] = int(eng.n_gap_fills)
    perf["gap_penalty_irt"] = round(float(eng.gap_penalty_irt), 2)
    perf["sessions_defensive"] = int(curve.attrs.get("sessions_defensive", 0))
    n_sess = int(bars["DateTime"].nunique())
    perf["sessions"] = n_sess
    if n_sess > 0 and perf["final_equity"] > 0:
        perf["annualised_return_pct"] = round(
            100.0 * ((perf["final_equity"] / args.initial_equity) ** (252.0 / n_sess) - 1.0), 3)
    else:
        perf["annualised_return_pct"] = 0.0
    return trades, curve, perf


def build_frame(args, regimes_src: str = "ew20"):
    df = pd.read_parquet(args.dataset)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    micro = [c for c in p8d.MICRO_FEATURES if c not in p9.DROPPED_PROXIES]
    df = df.drop(columns=[c for c in p9.DROPPED_PROXIES if c in df.columns])
    df = p7.add_swing_features(df, zz_pct=args.zz_pct, pivot_w=args.pivot_w,
                               atr_w=args.atr_w, sq_win=args.sq_win)
    df = add_swing_block(df, horizon=args.horizon, mfe_thr=args.mfe_threshold)
    keep = list(p5.TECH) + list(p7.SWING_FEATURES) + micro + SWING_FEATURES
    for c in keep:
        df[c] = pd.to_numeric(df[c], errors="coerce").replace(
            [np.inf, -np.inf], np.nan).fillna(0.0)
    regimes = p10.build_regimes(df, None, args.sma_win, args.vol_win, args.vol_q)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    df = df.merge(pd.DataFrame([{"DateTime": k, "regime": v}
                               for k, v in regimes[regimes_src].items()]),
                  on="DateTime", how="left")
    df["regime"] = df["regime"].fillna(1.0)
    df = df.dropna(subset=["fwd_mfe", SWING_LABEL, SWING_TARGET]).reset_index(drop=True)
    return df, keep, regimes[regimes_src]

# ---------------------------------------------------------------------------
# Walk-forward 2022-2025 + inflation audit
# ---------------------------------------------------------------------------
def alpha_vs_cpi(net_cum_pct: float, years: List[int]) -> Dict[str, float]:
    cpi = cpi_cumulative(years)
    return {"cpi_cumulative_pct": round(cpi, 2),
            "cpi_annualised_pct": round(cpi_annualised(years), 2),
            "real_cumulative_pct": round(net_cum_pct - cpi, 2),
            "real_annualised_pp": round(
                ((1 + net_cum_pct / 100.0) / (1 + cpi / 100.0)) ** (1.0 / len(years)) * 100.0
                - 100.0, 2)}


def run(args) -> Dict[str, Any]:
    t0 = time.time()
    df, feats, reg = build_frame(args, args.regime_source)
    logger.info("SWING frame: %d rows | %d tickers | %s .. %s", len(df),
                df["Symbol"].nunique(), df["DateTime"].min().date(),
                df["DateTime"].max().date())
    logger.info("Features %d | horizon %d sessions | label = MFE >= +%.0f%% | "
                "base rate %.2f%% | median fwd MFE %.2f%% | median fwd MAE %.2f%%",
                len(feats), args.horizon, 100 * args.mfe_threshold,
                100 * df[SWING_LABEL].mean(), 100 * df["fwd_mfe"].median(),
                100 * df["fwd_mae"].median())
    logger.info("Defensive rotation: %.4f %%/yr assumed IRT yield (%s)",
                args.defensive_yield,
                "PURE CASH" if args.defensive_yield == 0 else "SCENARIO ASSUMPTION")

    configs = build_configs(args)
    X = df[feats].to_numpy(dtype=np.float32)
    y_r = df[SWING_TARGET].to_numpy(dtype=np.float32)   # forward reward/risk
    y_c = df[SWING_LABEL].to_numpy(dtype=np.float32)    # +15%% expansion flag
    rows, bh_rows, diag, all_tr, all_cv = [], [], [], [], []

    for year in args.years:
        tr, va, te = p10.year_split(df, int(year), args.valid_months)
        if len(tr) < 500 or len(va) < 100 or len(te) < 100:
            logger.warning("year %s skipped (tr=%d va=%d te=%d)", year,
                           len(tr), len(va), len(te))
            continue
        Xtr, Xva, Xte = X[tr.index], X[va.index], X[te.index]
        atr_ref = tr.groupby("Symbol")["atr_pct"].median().to_dict()
        t = time.time()
        reg_m, clf, params, trials = p5.tune_lightgbm(
            Xtr, y_r[tr.index], y_c[tr.index], Xva, y_r[va.index], y_c[va.index],
            args.trials, args.seed)
        p_va, p_te = clf.predict_proba(Xva)[:, 1], clf.predict_proba(Xte)[:, 1]
        # NOTE: accuracy at p=0.5 is meaningless for a ~12 % base rate (always-zero
        # scores 88 %). The useful diagnostics are top-quintile LIFT and, after the
        # cut-off is chosen, PRECISION at that cut-off.
        lift = (float(df.loc[te.index][SWING_LABEL][p_te >= np.percentile(p_te, 80)].mean())
                / max(float(df.loc[te.index][SWING_LABEL].mean()), 1e-9))
        auc = float(roc_auc_score(y_c[te.index], p_te))
        logger.info("[%s] train %d | valid %d | test %d rows %d sess | AUC %.3f | "
                    "top-quintile lift %.2fx | fit %.0fs",
                    year, len(tr), len(va), len(te), te["DateTime"].nunique(),
                    auc, lift, time.time() - t)

        grid = []
        # Cut-offs are chosen as QUANTILES of the validation p_up distribution.
        # Absolute cut-offs are unusable here: the swing label base rate is ~12 %,
        # so LightGBM's probabilities sit in a narrow low band and any fixed value
        # selects either ~everything or ~nothing. A quantile directly controls how
        # selective the model is (e.g. 0.90 = trade only the top decile of setups).
        thr_grid = ([float(np.quantile(p_va, q)) for q in args.threshold_quantiles]
                    if args.threshold_quantiles else [float(t) for t in args.thresholds])
        for cname, cfg in configs.items():
            for thr in thr_grid:
                _, _, perf = run_backtest(va, p_va, thr, cfg, args, atr_ref, reg)
                grid.append({"year": year, "config": cname, "threshold": thr,
                             "score": round(p9.selection_score(perf, args.dd_penalty), 3),
                             "valid_return_pct": perf["cumulative_return_pct"],
                             "valid_maxdd_pct": perf["max_drawdown_pct"],
                             "valid_trades": perf["num_trades"]})
        gdf = pd.DataFrame(grid)
        live = gdf[gdf["valid_trades"] >= args.min_valid_trades]
        if len(live):
            best = live.loc[live["score"].idxmax()]
        else:
            logger.warning("[%s] no candidate reached %d trades; using full grid",
                           year, args.min_valid_trades)
            best = gdf.loc[gdf["score"].idxmax()]
        logger.info("[%s] VALID selected %s @ %.4f (score %+.3f)", year,
                    best["config"], best["threshold"], best["score"])

        cfg, thr = configs[best["config"]], float(best["threshold"])
        trades, curve, perf = run_backtest(te, p_te, thr, cfg, args, atr_ref, reg)
        _, _, perf0 = run_backtest(te, p_te, thr, cfg, args, atr_ref, reg, friction=False)
        if args.save_trades:
            args.outdir.mkdir(parents=True, exist_ok=True)
            pd.DataFrame(trades).to_csv(args.outdir / f"trades_{year}.csv", index=False)
            curve.to_csv(args.outdir / f"equity_{year}.csv", index=False)
            all_tr.append(pd.DataFrame(trades).assign(year=year))
            all_cv.append(curve.assign(year=year))
        bh = p10.buy_hold_year(df, int(year), args.fee_per_side)
        risk_on = 100.0 * float(np.mean([reg.get(pd.Timestamp(d), 1)
                                         for d in te["DateTime"].unique()]))
        cpi_y = IRAN_CPI[int(year)]
        res_base = round(100.0 * float(df.loc[te.index][SWING_LABEL].mean()), 2)
        prec_thr = 100.0 * float(df.loc[te.index][SWING_LABEL][p_te >= thr].mean()) \
            if int((p_te >= thr).sum()) else 0.0
        n_signals = int((p_te >= thr).sum())
        row = {"year": year, "config": best["config"], "threshold": round(thr, 4),
               "thr_quantile": next((q for q, v in zip(args.threshold_quantiles, thr_grid)
                                     if abs(v - thr) < 1e-12), None)
               if args.threshold_quantiles else None,
               "sessions": perf["sessions"], "regime_riskon_pct": round(risk_on, 1),
               "swing_auc": round(auc, 3), "swing_lift_x": round(lift, 2),
               "swing_precision_at_thr_pct": round(prec_thr, 2),
               "swing_base_rate_pct": res_base, "signals_pct_of_bars": round(
                   100.0 * n_signals / max(len(te), 1), 2),
               "annualised_return_pct": perf["annualised_return_pct"],
               "cumulative_return_pct": perf["cumulative_return_pct"],
               "max_drawdown_pct": perf["max_drawdown_pct"], "sharpe": perf["sharpe"],
               "calmar": perf["calmar"], "profit_factor": perf["profit_factor"],
               "win_rate_pct": perf["win_rate_pct"], "num_trades": perf["num_trades"],
               "avg_holding_days": perf["avg_holding_days"],
               "median_holding_days": perf["median_holding_days"],
               "total_fees": perf["total_fees"], "gap_fills": perf["gap_fills"],
               "sessions_defensive": perf["sessions_defensive"],
               "defensive_contribution_pct": round(
                   (1 + args.defensive_yield / 100.0) **
                   (perf["sessions_defensive"] / 252.0) * 100 - 100, 3),
               "frictionless_return_pct": perf0["cumulative_return_pct"],
               "friction_cost_pp": round(perf0["cumulative_return_pct"]
                                         - perf["cumulative_return_pct"], 2),
               "buy_hold_pct": bh.get("net_of_fees_pct"),
               "iran_cpi_pct": cpi_y,
               "real_return_pct": round(perf["cumulative_return_pct"] - cpi_y, 2),
               "beat_cpi": bool(perf["cumulative_return_pct"] > cpi_y)}
        rows.append(row)
        bh_rows.append({"year": year, "buy_hold_net_pct": bh.get("net_of_fees_pct"),
                        "iran_cpi_pct": cpi_y})
        diag.append({"year": year, "config": best["config"],
                     "exit_mix": perf["exit_reasons"]})

    res = {"params": vars(args) if not isinstance(args, dict) else args,
           "years": args.years, "regime_source": args.regime_source,
           "defensive_yield": args.defensive_yield, "horizon": args.horizon,
           "mfe_threshold": args.mfe_threshold, "label_base_rate_pct": round(100 * float(df[SWING_LABEL].mean()), 2),
           "n_features": len(feats), "per_year": rows, "diagnostics": diag,
           "runtime_seconds": round(time.time() - t0, 1)}
    if rows:
        rdf = pd.DataFrame(rows)
        cum = float(np.prod(1.0 + rdf["cumulative_return_pct"] / 100.0) - 1.0) * 100.0
        yrs = list(rdf["year"])
        res["aggregate"] = {
            "years": yrs, "cumulative_return_pct": round(cum, 2),
            "annualised_return_pct": round(((1 + cum / 100) ** (1.0 / len(yrs)) - 1) * 100, 3),
            "mean_sharpe": round(float(rdf["sharpe"].mean()), 3),
            "min_sharpe": round(float(rdf["sharpe"].min()), 3),
            "worst_maxdd_pct": round(float(rdf["max_drawdown_pct"].min()), 2),
            "mean_maxdd_pct": round(float(rdf["max_drawdown_pct"].mean()), 2),
            "mean_profit_factor": round(float(rdf["profit_factor"].replace([np.inf], np.nan).mean()), 3),
            "mean_win_rate_pct": round(float(rdf["win_rate_pct"].mean()), 2),
            "mean_holding_days": round(float(rdf["avg_holding_days"].mean()), 2),
            "total_trades": int(rdf["num_trades"].sum()),
            "total_fees": round(float(rdf["total_fees"].sum()), 2),
            "total_gap_fills": int(rdf["gap_fills"].sum()),
            "total_friction_cost_pp": round(float(rdf["friction_cost_pp"].sum()), 2),
            **alpha_vs_cpi(cum, yrs),
            "years_beating_cpi": int(rdf["beat_cpi"].sum()), "n_years": len(yrs)}
        res["mandate"] = mandate_check(rdf, res["aggregate"], args)
    return res

# ---------------------------------------------------------------------------
# Mandate + reporting
# ---------------------------------------------------------------------------
def mandate_check(rdf: pd.DataFrame, agg: Dict[str, Any], args) -> Dict[str, Any]:
    checks = {
        "every_year_net_ge_30pct": {"value": round(float(rdf["annualised_return_pct"].min()), 2),
                                     "required": ">= 30.0",
                                     "pass": bool((rdf["annualised_return_pct"] >= 30.0).all())},
        "every_year_beats_iran_cpi": {"value": int(rdf["beat_cpi"].sum()),
                                      "required": f"{len(rdf)}/{len(rdf)}",
                                      "pass": bool(rdf["beat_cpi"].all())},
        "aggregate_beats_cpi": {"value": agg.get("real_cumulative_pct"),
                                "required": "> 0 %",
                                "pass": bool(agg.get("real_cumulative_pct", -1) > 0)},
        "mean_sharpe_gt_1": {"value": agg.get("mean_sharpe"), "required": "> 1.0",
                             "pass": bool(agg.get("mean_sharpe", 0) > 1.0)},
        "worst_dd_lt_20pct": {"value": agg.get("worst_maxdd_pct"), "required": "> -20 %",
                              "pass": bool(agg.get("worst_maxdd_pct", -99) > -20.0)},
    }
    return {"checks": checks, "passed": bool(all(c["pass"] for c in checks.values())),
            "n_passed": int(sum(c["pass"] for c in checks.values())),
            "n_checks": len(checks)}


def print_report(res: Dict[str, Any], args) -> None:
    rdf = pd.DataFrame(res["per_year"])
    agg = res.get("aggregate", {})
    line = "=" * 150
    print("\n" + line)
    print("  PHASE 11 - SWING / BREAKOUT PIVOT WITH DEFENSIVE ROTATION")
    print("  Frictions ALWAYS on: 20 bps slippage/fill, gap-through-stop fills, "
          f"{100 * args.fee_per_side:.3f} %/side fees")
    print(f"  Swing horizon {res['horizon']} sessions | label = forward MFE >= "
          f"+{100 * res['mfe_threshold']:.0f} % | base rate {res['label_base_rate_pct']} %")
    print(f"  Defensive rotation in bear regimes: {res['defensive_yield']:.4f} %/yr IRT "
          f"({'PURE CASH FLOOR' if not res['defensive_yield'] else 'SCENARIO ASSUMPTION - no real gold series'})")
    print(line)
    print("  PER-YEAR WALK-FORWARD (each year selects config on its own prior %d-month validation)"
          % args.valid_months)
    cols = ["year", "config", "threshold", "thr_quantile", "regime_riskon_pct", "swing_auc",
            "swing_lift_x", "swing_precision_at_thr_pct", "swing_base_rate_pct",
            "signals_pct_of_bars", "annualised_return_pct", "cumulative_return_pct",
            "max_drawdown_pct", "sharpe", "calmar", "profit_factor", "win_rate_pct",
            "num_trades", "avg_holding_days", "sessions_defensive", "total_fees",
            "gap_fills", "frictionless_return_pct", "friction_cost_pp", "buy_hold_pct",
            "iran_cpi_pct", "real_return_pct", "beat_cpi"]
    print(rdf[cols].to_string(index=False))
    print("-" * 150)
    print(f"  cum net {agg.get('cumulative_return_pct'):+.2f} % | ANNUALISED NET "
          f"{agg.get('annualised_return_pct'):+.2f} %  vs  IRAN CPI ANNUALISED "
          f"{agg.get('cpi_annualised_pct'):+.2f} %")
    print(f"  cumulative net {agg.get('cumulative_return_pct'):+.2f} %  vs  cumulative CPI "
          f"{agg.get('cpi_cumulative_pct'):+.2f} %  ->  REAL {agg.get('real_cumulative_pct'):+.2f} % "
          f"({agg.get('real_annualised_pp'):+.2f} pp/yr)")
    print(f"  worst MaxDD {agg.get('worst_maxdd_pct'):.2f} % | mean MaxDD {agg.get('mean_maxdd_pct'):.2f} % "
          f"| mean Sharpe {agg.get('mean_sharpe'):.3f} (min {agg.get('min_sharpe'):.3f})")
    print(f"  mean PF {agg.get('mean_profit_factor')} | mean win {agg.get('mean_win_rate_pct')} % "
          f"| mean hold {agg.get('mean_holding_days')} sessions | {agg.get('total_trades')} trades")
    print(f"  total fees {agg.get('total_fees'):,.0f} | {agg.get('total_gap_fills')} gap fills "
          f"| friction cost {agg.get('total_friction_cost_pp'):.2f} pp cumulative")
    print(f"  years beating Iran CPI: {agg.get('years_beating_cpi')}/{agg.get('n_years')}")
    print("-" * 150)
    print("  MANDATE CHECK (maximise net return & beat inflation, robustly)")
    sym = {True: "PASS", False: "FAIL"}
    for name, c in res["mandate"]["checks"].items():
        print(f"    {sym[c['pass']]:<4}  {name:<32} value {str(c['value']):>10}   required {c['required']}")
    print(f"  OVERALL: {res['mandate']['n_passed']}/{res['mandate']['n_checks']} checks passed -> "
          f"{'MANDATE MET' if res['mandate']['passed'] else 'MANDATE NOT MET'}")
    print(line)
    print("  EXIT MIX")
    for d in res["diagnostics"]:
        print(f"    {d['year']} {d['config']:<16} {d['exit_mix']}")
    print(line)
    print(f"  runtime {res['runtime_seconds']} s")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Phase 11 swing/breakout pivot with "
                                            "defensive rotation and CPI audit")
    p.add_argument("--dataset", type=Path, default=DATASET)
    p.add_argument("--outdir", type=Path, default=OUTDIR)
    p.add_argument("--index", type=str, default=str(OUTDIR / "tedpix_index.csv"),
                   help="optional real index CSV (date,close); unavailable publicly")
    p.add_argument("--regime-source", type=str, default="ew20",
                   choices=["ew20", "median20", "sector", "split_half_odd", "split_half_even"])
    p.add_argument("--years", type=int, nargs="+", default=[2022, 2023, 2024, 2025])
    p.add_argument("--horizon", type=int, default=10, help="forward swing horizon (sessions)")
    p.add_argument("--mfe-threshold", type=float, default=0.15,
                   help="forward MFE that defines a 'major move' label")
    p.add_argument("--thresholds", type=float, nargs="+", default=None,
                   help="absolute p_up cut-offs; used only when "
                        "--threshold-quantiles is empty")
    p.add_argument("--threshold-quantiles", type=float, nargs="+",
                   default=[0.70, 0.80, 0.85, 0.90, 0.95],
                   help="entry cut-offs as quantiles of the validation p_up "
                        "distribution (0.90 = trade only the top 10%% of setups). "
                        "Use --thresholds only if you want absolute cut-offs.")
    p.add_argument("--reversal-frac", type=float, default=0.60,
                   help="model-reversal exit fires when p_up < FRAC * entry cut-off")
    p.add_argument("--defensive-yield", type=float, default=0.0,
                   help="annualised %% IRT yield of the gold/cash proxy in bear regimes "
                        "(SCENARIO PARAMETER: no real Iranian gold series is obtainable). "
                        "0 = pure cash floor.")
    p.add_argument("--sl-atr", type=float, default=1.5)
    p.add_argument("--tp-atr", type=float, default=6.0)
    p.add_argument("--trail-atr", type=float, default=3.0)
    p.add_argument("--reversal-thr", type=float, default=0.35)
    p.add_argument("--stag-sessions", type=int, default=7)
    p.add_argument("--trials", type=int, default=8)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--valid-months", type=int, default=6)
    p.add_argument("--min-valid-trades", type=int, default=8)
    p.add_argument("--dd-penalty", type=float, default=2.0)
    p.add_argument("--fee-per-side", type=float, default=0.00625)
    p.add_argument("--slippage-bps", type=float, default=20.0)
    p.add_argument("--initial-equity", type=float, default=1_000_000.0)
    p.add_argument("--risk-fraction", type=float, default=0.25)
    p.add_argument("--max-exposure", type=float, default=0.90)
    p.add_argument("--max-positions", type=int, default=6)
    p.add_argument("--sma-win", type=int, default=20)
    p.add_argument("--vol-win", type=int, default=20)
    p.add_argument("--vol-q", type=float, default=0.80)
    p.add_argument("--zz-pct", type=float, default=0.06)
    p.add_argument("--pivot-w", type=int, default=3)
    p.add_argument("--atr-w", type=int, default=14)
    p.add_argument("--sq-win", type=int, default=60)
    p.add_argument("--save-trades", action="store_true")
    p.add_argument("--log-level", type=str, default="INFO")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    res = run(args)
    print_report(res, args)
    args.outdir.mkdir(parents=True, exist_ok=True)
    (args.outdir / "phase11_metrics.json").write_text(
        json.dumps(res, indent=2, default=str), encoding="utf-8")
    if res["per_year"]:
        pd.DataFrame(res["per_year"]).to_csv(args.outdir / "phase11_swing.csv", index=False)
    logger.info("artifacts in %s", args.outdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())