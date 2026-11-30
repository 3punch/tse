"""
phase7_swing_strategy.py
------------------------
Phase 7: adaptive swing-trading strategy on daily bars with dynamic exits.

Why Phase 7 exists
------------------
Phase 6 enters on high-confidence model signals and exits on a FIXED 2% stop /
6% target (trailing off by default). That rigid bracket liquidates a strong
trend at +6% and chops out on noise at -2%. Phase 6 also never re-consults the
model after entry, so it cannot react to a reversal, and it has no notion of
where the local valleys and peaks are.

What Phase 7 adds
-----------------
1. VALLEY / PEAK FEATURES - strictly causal (see `add_swing_features`):
   confirmed ZigZag swing highs/lows, confirmed pivots, RSI divergence against
   successive swings, Bollinger squeeze release, distance to the nearest swing,
   and composite `valley_score` (oversold) / `peak_score` (overbought).

2. DYNAMIC EXIT ENGINE (`AdaptiveExitEngine`) - NO mandatory time exit:
   * ATR-based dynamic stop and target (volatility-adaptive, per symbol)
   * soft target: hitting TP arms a breakeven stop and hands the position to the
     trailing stop, so a favourable trend keeps running
   * Chandelier trailing stop ratcheting on the highest close since entry
   * model reversal exit (probability collapse while the trade is in profit)
   * peak exit (close near a confirmed swing high / overbought zone)
   * NO bar-count or clock-based exit exists anywhere in this file

3. VALLEY-WEIGHTED SIZING - entries near oversold valleys are sized up (capped).

4. ABLATION - the `phase6_fixed` config reproduces the Phase-6 bracket inside the
   new engine so the comparison is like-for-like before layering on the deltas.

Usage:
    python src/models/phase7_swing_strategy.py --timeframe 1d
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

import phase5_benchmark_1h as p5  # noqa: E402
import phase6_daily_strategy as p6  # noqa: E402

logger = logging.getLogger("phase7")

DATA = {
    "1d": REPO_ROOT / ".cache" / "phase6" / "merged_stock_news_1d.parquet",
    "1h": REPO_ROOT / ".cache" / "phase5" / "merged_stock_news_1h.parquet",
}
OUTDIR = REPO_ROOT / ".cache" / "phase7"
TRADING_DAYS = 252

# Phase 6 reference: 1d / xgboost / thr 0.70 -> +19.761 %
PHASE6_BASELINE_PCT = 19.761

SWING_FEATURES = ["atr_pct", "dist_to_swing_low_pct", "dist_to_swing_high_pct",
                  "bars_since_swing_low", "bars_since_swing_high",
                  "rsi_bull_div", "rsi_bear_div", "bb_squeeze", "bb_squeeze_rel",
                  "valley_score", "peak_score"]

# ---------------------------------------------------------------------------
# 1. Valley / peak feature engineering (every feature is causal)
# ---------------------------------------------------------------------------
def _zigzag_causal(high, low, close, zz_pct):
    """Causal ZigZag: publish the most recently CONFIRMED swing high/low per bar.

    A swing low is only confirmed once price has rebounded `zz_pct` from it, so
    the value emitted on bar i never uses information from any bar > i.
    """
    n = len(close)
    last_hi = np.full(n, np.nan)
    last_lo = np.full(n, np.nan)
    if n == 0:
        return last_hi, last_lo
    run_hi, run_lo = float(high[0]), float(low[0])
    sh = sl = np.nan
    for i in range(n):
        run_hi = max(run_hi, float(high[i]))
        run_lo = min(run_lo, float(low[i]))
        px = float(close[i])
        if px >= run_lo * (1.0 + zz_pct):
            sl, run_hi, run_lo = run_lo, float(high[i]), float(low[i])
        if px <= run_hi * (1.0 - zz_pct):
            sh, run_lo, run_hi = run_hi, float(low[i]), float(high[i])
        last_hi[i], last_lo[i] = sh, sl
    return last_hi, last_lo


def add_swing_features(df, *, zz_pct=0.06, pivot_w=3, atr_w=14, sq_win=60):
    """Attach causal valley/peak features to every symbol of a bar frame."""
    frames = []
    for _, g in df.groupby("Symbol", sort=False):
        g = g.sort_values("DateTime").copy()
        high = g["High"].to_numpy(float)
        low = g["Low"].to_numpy(float)
        close = g["Close"].to_numpy(float)
        n = len(g)

        # ---- ATR (Wilder): drives the dynamic stop / target ----
        prev_close = np.r_[np.nan, close[:-1]]
        tr = np.nanmax(np.vstack([high - low,
                                  np.abs(high - prev_close),
                                  np.abs(low - prev_close)]), axis=0)
        atr = pd.Series(tr).ewm(alpha=1.0 / atr_w, adjust=False).mean().to_numpy()
        g["atr_14"] = atr
        g["atr_pct"] = np.divide(atr, close, out=np.zeros(n), where=close > 0)

        # ---- confirmed ZigZag swings ----
        sh, sl = _zigzag_causal(high, low, close, zz_pct)
        g["swing_high"] = sh
        g["swing_low"] = sl
        g["dist_to_swing_low_pct"] = np.where(np.isnan(sl), np.nan, (close - sl) / close)
        g["dist_to_swing_high_pct"] = np.where(np.isnan(sh), np.nan, (sh - close) / close)
        for col, series in (("bars_since_swing_low", sl), ("bars_since_swing_high", sh)):
            cnt = pd.Series(series).notna().cumsum() - 1
            g[col] = cnt.where(pd.Series(series).notna()).ffill().fillna(0.0)

        # ---- confirmed pivots (revealed `pivot_w` bars late, hence causal) ----
        w = pivot_w
        is_ph = (pd.Series(high).rolling(2 * w + 1, center=True).max()
                 .eq(pd.Series(high)).to_numpy())
        is_pl = (pd.Series(low).rolling(2 * w + 1, center=True).min()
                 .eq(pd.Series(low)).to_numpy())
        g["pivot_high_conf"] = pd.Series(np.where(is_ph, high, np.nan)).shift(w).ffill()
        g["pivot_low_conf"] = pd.Series(np.where(is_pl, low, np.nan)).shift(w).ffill()

        # ---- RSI divergence against successive confirmed swings ----
        rsi = g["rsi_14"].to_numpy(float)
        bull = np.zeros(n)
        bear = np.zeros(n)
        p_lo_px = p_lo_rsi = p_hi_px = p_hi_rsi = np.nan
        for i in range(n):
            if not np.isnan(sl[i]):
                if not np.isnan(p_lo_px) and sl[i] < p_lo_px and rsi[i] > p_lo_rsi:
                    bull[i] = 1.0
                p_lo_px, p_lo_rsi = sl[i], rsi[i]
            if not np.isnan(sh[i]):
                if not np.isnan(p_hi_px) and sh[i] > p_hi_px and rsi[i] < p_hi_rsi:
                    bear[i] = 1.0
                p_hi_px, p_hi_rsi = sh[i], rsi[i]
        g["rsi_bull_div"] = bull
        g["rsi_bear_div"] = bear

        # ---- Bollinger squeeze and its release ----
        width = g["bb_width"].astype(float)
        q20 = width.rolling(sq_win, min_periods=20).quantile(0.20)
        g["bb_squeeze"] = (width <= q20).astype(float)
        g["bb_squeeze_rel"] = np.divide(width, q20, out=np.zeros(n),
                                        where=q20.fillna(0.0).to_numpy() > 0)

        # ---- composite valley / peak scores in [0, 1] ----
        rsi_f = g["rsi_14"].astype(float)
        oversold = np.clip((40.0 - rsi_f) / 20.0, 0.0, 1.0)
        overbought = np.clip((rsi_f - 60.0) / 20.0, 0.0, 1.0)
        bb_low = np.clip((0.30 - g["bb_pct_b"].astype(float)) / 0.30, 0.0, 1.0)
        bb_high = np.clip((g["bb_pct_b"].astype(float) - 0.70) / 0.30, 0.0, 1.0)
        near_lo = pd.Series(np.clip(
            1.0 - g["dist_to_swing_low_pct"].astype(float) / max(zz_pct, 1e-9),
            0.0, 1.0)).fillna(0.0).to_numpy()
        near_hi = pd.Series(np.clip(
            1.0 - g["dist_to_swing_high_pct"].astype(float) / max(zz_pct, 1e-9),
            0.0, 1.0)).fillna(0.0).to_numpy()
        squeeze = g["bb_squeeze"].to_numpy(float)

        g["valley_score"] = np.clip(
            0.34 * oversold + 0.22 * bb_low + 0.22 * near_lo
            + 0.12 * bull + 0.10 * squeeze, 0.0, 1.0)
        g["peak_score"] = np.clip(
            0.34 * overbought + 0.22 * bb_high + 0.22 * near_hi
            + 0.12 * bear + 0.10 * (1.0 - squeeze), 0.0, 1.0)
        frames.append(g)

    return pd.concat(frames, ignore_index=True).sort_values(
        ["DateTime", "Symbol"]).reset_index(drop=True)

# ---------------------------------------------------------------------------
# 2. Dynamic exit engine
# ---------------------------------------------------------------------------
class AdaptiveExitEngine:
    """Event-driven backtester with volatility-adaptive exits and NO time exit.

    Exits are ONLY:
        a) dynamic take-profit   -- ATR-scaled (or fixed) target
        b) dynamic stop-loss     -- ATR-scaled (or fixed) stop, ratchets up
        c) trailing stop         -- Chandelier: highest close since entry - k*ATR
        d) model reversal        -- p_up collapses below `reversal_thr` in profit
        e) peak exit             -- overbought / pressed against a swing high
        f) end of test           -- liquidation only

    There is deliberately no bar-count, clock or calendar-based exit: a position
    is held for as long as the trend remains favourable.
    """

    def __init__(self, *, fee_pct=0.00625, max_positions=5, initial_equity=100000.0,
                 risk_fraction=0.8, allow_short=False,
                 sl_mode="atr", sl_atr=1.5, sl_fixed=0.02,
                 tp_mode="trail", tp_atr=3.0, tp_fixed=0.06,
                 trail_mode="chandelier", trail_atr=2.0, trail_fixed=0.0,
                 use_reversal=False, reversal_thr=0.50,
                 use_peak_exit=False, peak_score_thr=0.75, peak_prox=0.02,
                 valley_boost=0.0, name="custom"):
        self.fee = fee_pct
        self.max_positions = max_positions
        self.equity0 = initial_equity
        self.risk_fraction = risk_fraction
        self.allow_short = allow_short
        self.sl_mode, self.sl_atr, self.sl_fixed = sl_mode, sl_atr, sl_fixed
        self.tp_mode, self.tp_atr, self.tp_fixed = tp_mode, tp_atr, tp_fixed
        self.trail_mode, self.trail_atr, self.trail_fixed = (
            trail_mode, trail_atr, trail_fixed)
        self.use_reversal, self.reversal_thr = use_reversal, reversal_thr
        self.use_peak_exit, self.peak_score_thr, self.peak_prox = (
            use_peak_exit, peak_score_thr, peak_prox)
        self.valley_boost = valley_boost
        self.name = name

    def _levels(self, side, px, atr_pct):
        """Dynamic stop/target from ATR, or fixed fractions when configured."""
        sl = max(0.005, self.sl_atr * atr_pct) if self.sl_mode == "atr" else self.sl_fixed
        tp = max(0.01, self.tp_atr * atr_pct) if self.tp_mode == "atr" else self.tp_fixed
        return ((px * (1 - sl), px * (1 + tp)) if side == 1
                else (px * (1 + sl), px * (1 - tp)))

    def _manage(self, bar, pos, sig_now):
        """Return (reason, price) when the open position must close on this bar."""
        side = pos["side"]
        close, high, low = float(bar["Close"]), float(bar["High"]), float(bar["Low"])
        gain = (close / pos["entry_price"] - 1.0) * side

        # (c) Chandelier trail ratchets on the highest close since entry
        pos["peak_close"] = max(pos["peak_close"], close)
        if self.trail_mode == "chandelier" and self.trail_atr > 0:
            pos["stop"] = max(pos["stop"],
                              pos["peak_close"] * (1.0 - self.trail_atr * pos["atr_pct"]))
        elif self.trail_mode == "fixed" and self.trail_fixed > 0:
            pos["stop"] = max(pos["stop"], pos["peak_close"] * (1.0 - self.trail_fixed))

        # (b) stop evaluated first -- pessimistic when one bar touches both levels
        if side == 1 and low <= pos["stop"]:
            return ("trail_stop" if pos["stop"] > pos["entry_price"]
                    else "stop_loss", pos["stop"])
        if side == -1 and high >= pos["stop"]:
            return ("trail_stop" if pos["stop"] < pos["entry_price"]
                    else "stop_loss", pos["stop"])

        # (a) target: 'hard' closes; 'trail' arms breakeven and hands over
        if self.tp_mode == "hard":
            if (side == 1 and high >= pos["target"]) or (side == -1 and low <= pos["target"]):
                return "take_profit", pos["target"]
        elif not pos["tp_armed"]:
            hit = (side == 1 and high >= pos["target"]) or (side == -1 and low <= pos["target"])
            if hit:
                pos["tp_armed"] = True
                pos["stop"] = (max(pos["stop"], pos["entry_price"]) if side == 1
                               else min(pos["stop"], pos["entry_price"]))

        # (d)/(e) signal-driven exits read the PREVIOUS bar's info (no lookahead)
        if sig_now is not None and gain > 0:
            if self.use_reversal and sig_now.get("p_up", 1.0) < self.reversal_thr:
                return "model_reversal", close
            if self.use_peak_exit:
                prox = sig_now.get("dist_to_swing_high_pct")
                if (sig_now.get("peak_score", 0.0) >= self.peak_score_thr
                        and prox is not None and not np.isnan(prox)
                        and prox <= self.peak_prox):
                    return "peak_exit", close
        return None
    def _record(self, trades, pos, px, reason, exit_date, bar_index, cash):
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
            "bars_held": int(bar_index - pos["entry_index"]),
            "entry_valley_score": round(float(pos.get("valley_score", 0.0)), 3),
            "tp_armed": bool(pos.get("tp_armed", False)),
        })
        return cash

    def run(self, bars, signals):
        """Walk the bars chronologically: manage positions, then fill new entries.

        A signal produced on bar t is filled at the OPEN of bar t+1, so the model
        never trades on information from inside its own execution bar.
        """
        cash = self.equity0
        open_pos = {}
        trades = []
        curve = []
        all_dates = sorted(bars["DateTime"].unique())
        by_date = {d: bars[bars["DateTime"] == d] for d in all_dates}

        def marked_equity(closes):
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
                sig_now = signals.get((sym, prev)) if prev is not None else None
                hit = self._manage(row.iloc[0], pos, sig_now)
                if hit:
                    reason, px = hit
                    cash = self._record(trades, pos, px, reason, date, i, cash)
                    del open_pos[sym]

            # 2) entries filled at today's open from the previous bar's signal
            if prev is not None and len(open_pos) < self.max_positions:
                slot = marked_equity(closes) * self.risk_fraction / max(1, self.max_positions)
                for _, srow in day.iterrows():
                    sym = str(srow["Symbol"])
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
                    atr_pct = float(sig.get("atr_pct") or 0.0)
                    if not np.isfinite(atr_pct) or atr_pct <= 0:
                        atr_pct = 0.02
                    # valley-weighted sizing: deploy more capital near oversold valleys
                    boost = 1.0 + self.valley_boost * float(sig.get("valley_score", 0.0))
                    shares = (slot * boost) / px
                    cash -= px * shares * self.fee          # entry-side cost
                    stop, target = self._levels(side, px, atr_pct)
                    open_pos[sym] = {
                        "symbol": sym, "side": side, "entry_price": px, "shares": shares,
                        "entry_date": str(pd.Timestamp(date).date()), "entry_index": i,
                        "stop": stop, "target": target, "peak_close": px,
                        "atr_pct": atr_pct, "tp_armed": False,
                        "valley_score": float(sig.get("valley_score", 0.0)),
                    }

            curve.append({"date": str(pd.Timestamp(date).date()),
                          "equity": round(marked_equity(closes), 2),
                          "open_positions": len(open_pos)})

        # 3) liquidate whatever is still open at the final close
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

        return trades, pd.DataFrame(curve)

# ---------------------------------------------------------------------------
# 3. Performance metrics
# ---------------------------------------------------------------------------
def performance_metrics(trades, curve, initial_equity):
    """Trading-performance statistics, including the average holding period."""
    out = {"num_trades": len(trades)}
    if not trades:
        out.update({"cumulative_return_pct": 0.0, "win_rate_pct": 0.0,
                    "profit_factor": 0.0, "avg_holding_days": 0.0,
                    "median_holding_days": 0.0, "max_holding_days": 0,
                    "max_drawdown_pct": 0.0, "sharpe": 0.0, "avg_return_pct": 0.0,
                    "final_equity": initial_equity, "total_fees": 0.0,
                    "exit_reasons": {}})
        return out
    pnls = np.array([t["net_pnl"] for t in trades], dtype=float)
    rets = np.array([t["return_pct"] for t in trades], dtype=float)
    held = np.array([t["bars_held"] for t in trades], dtype=float)
    wins, losses = pnls[pnls > 0], pnls[pnls < 0]
    final = float(curve["equity"].iloc[-1]) if len(curve) else initial_equity

    eq = curve["equity"].astype(float)
    drawdown = (eq - eq.cummax()) / eq.cummax()
    daily = eq.pct_change().dropna()
    sharpe = (float(daily.mean() / daily.std(ddof=1) * np.sqrt(TRADING_DAYS))
              if len(daily) > 1 and daily.std(ddof=1) > 0 else 0.0)

    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1

    out.update({
        "cumulative_return_pct": round(100.0 * (final / initial_equity - 1.0), 3),
        "final_equity": round(final, 2),
        "win_rate_pct": round(100.0 * float((pnls > 0).mean()), 2),
        "profit_factor": (round(float(wins.sum() / abs(losses.sum())), 3)
                          if losses.size else float("inf")),
        "avg_holding_days": round(float(held.mean()), 2),
        "median_holding_days": round(float(np.median(held)), 2),
        "max_holding_days": int(held.max()),
        "max_drawdown_pct": round(100.0 * float(drawdown.min()), 3),
        "sharpe": round(sharpe, 3),
        "avg_return_pct": round(float(rets.mean()), 3),
        "total_fees": round(float(sum(t["fee"] for t in trades)), 2),
        "exit_reasons": reasons,
    })
    return out


# ---------------------------------------------------------------------------
# 4. Ablation grid: Phase-6 control -> full Phase 7
# ---------------------------------------------------------------------------
def build_configs(args):
    """Named configurations layered from the Phase-6 bracket up to full Phase 7."""
    common = dict(fee_pct=args.fee_per_side, max_positions=args.max_positions,
                  initial_equity=args.initial_equity, risk_fraction=args.risk_fraction,
                  allow_short=args.allow_short)
    return {
        "phase6_fixed": dict(common, sl_mode="fixed", sl_fixed=args.stop_loss,
                             tp_mode="hard", tp_fixed=args.take_profit,
                             trail_mode="chandelier", trail_atr=0.0,
                             use_reversal=False, use_peak_exit=False, valley_boost=0.0),
        "atr_bracket": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                            tp_mode="hard", tp_atr=args.tp_atr,
                            trail_mode="chandelier", trail_atr=0.0,
                            use_reversal=False, use_peak_exit=False, valley_boost=0.0),
        "atr_trailing": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                             tp_mode="trail", tp_atr=args.tp_atr,
                             trail_mode="chandelier", trail_atr=args.trail_atr,
                             use_reversal=False, use_peak_exit=False, valley_boost=0.0),
        "atr_trailing_reversal": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                                      tp_mode="trail", tp_atr=args.tp_atr,
                                      trail_mode="chandelier", trail_atr=args.trail_atr,
                                      use_reversal=True, reversal_thr=args.reversal_thr,
                                      use_peak_exit=False, valley_boost=0.0),
        "swing_full": dict(common, sl_mode="atr", sl_atr=args.sl_atr,
                           tp_mode="trail", tp_atr=args.tp_atr,
                           trail_mode="chandelier", trail_atr=args.trail_atr,
                           use_reversal=True, reversal_thr=args.reversal_thr,
                           use_peak_exit=True, peak_score_thr=args.peak_score_thr,
                           peak_prox=args.peak_prox, valley_boost=args.valley_boost),
    }

# ---------------------------------------------------------------------------
# 5. Orchestration
# ---------------------------------------------------------------------------
def run_timeframe(args, tf):
    """Train once, then backtest every (config, threshold) pair on one timeframe."""
    t0 = time.time()
    data = Path(args.data) if args.data else DATA[tf]
    df = p6.load_bars(data)
    df = add_swing_features(df, zz_pct=args.zz_pct, pivot_w=args.pivot_w,
                            atr_w=args.atr_w, sq_win=args.sq_win)
    df[SWING_FEATURES] = df[SWING_FEATURES].replace(
        [np.inf, -np.inf], np.nan).fillna(0.0)
    feats = list(p5.FULL) + [c for c in SWING_FEATURES if c in df.columns]

    tr_i, va_i, te_i = p6.chrono_split(len(df))
    X = df[feats].to_numpy(dtype=np.float32)
    y_r = df["target_return"].to_numpy(dtype=np.float32)
    y_c = df["target_direction"].to_numpy(dtype=np.float32)
    Xtr, Xva, Xte = X[tr_i], X[va_i], X[te_i]
    ytr_r, ytr_c = y_r[tr_i], y_c[tr_i]
    yva_r, yva_c = y_r[va_i], y_c[va_i]
    logger.info("[%s] split %d/%d/%d | %d features (%d swing)", tf, len(tr_i),
                len(va_i), len(te_i), len(feats), len(SWING_FEATURES))

    test = df.iloc[te_i].copy()
    sweep_rows = []
    model_rows = []
    importance_rows = []
    configs = build_configs(args)

    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        t = time.time()
        if name == "lightgbm":
            reg, clf, params, trials = p5.tune_lightgbm(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        else:
            reg, clf, params, trials = p5.tune_xgboost(
                Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, args.trials, args.seed)
        fit_s = time.time() - t
        p_up = clf.predict_proba(Xte)[:, 1]
        pred_reg = reg.predict(Xte)
        rm = p5.regression_metrics(y_r[te_i], pred_reg)
        model_rows.append({
            "timeframe": tf, "model": name, "rows_train": len(tr_i),
            "rows_test": len(te_i), "n_features": len(feats),
            "directional_accuracy_pct": round(p5.direction_accuracy(
                y_r[te_i], pred_reg), 2),
            "direction_head_accuracy_pct": round(p5.classification_accuracy(
                y_c[te_i], p_up), 2),
            "mae": round(rm["mae"], 6), "rmse": round(rm["rmse"], 6),
            "r2": round(rm["r2"], 6), "fit_seconds": round(fit_s, 1),
            "tuning_trials": len(trials), "best_params": json.dumps(params, default=str)})
        p5.record_importance(importance_rows, f"{tf}/{name}",
                             p5.gbdt_importance(reg, feats))

        # Signal map for EVERY test bar: exits need p_up on non-entry bars too,
        # so the threshold is injected per sweep iteration below.
        base_signals = {}
        for (_, r), pu in zip(test.iterrows(), p_up):
            prox = float(r["dist_to_swing_high_pct"])
            base_signals[(str(r["Symbol"]), r["DateTime"])] = {
                "p_up": float(pu), "threshold": float(args.thresholds[0]),
                "atr_pct": float(r["atr_pct"]),
                "valley_score": float(r["valley_score"]),
                "peak_score": float(r["peak_score"]),
                "dist_to_swing_high_pct": prox if np.isfinite(prox) else np.nan,
            }

        for cfg_name, cfg in configs.items():
            for thr in args.thresholds:
                signals = {k: {**v, "threshold": thr} for k, v in base_signals.items()}
                engine = AdaptiveExitEngine(name=cfg_name, **cfg)
                trades, curve = engine.run(test, signals)
                perf = performance_metrics(trades, curve, args.initial_equity)
                stats = p6.signal_stats(p_up, y_c[te_i], thr)
                sweep_rows.append({
                    "timeframe": tf, "model": name, "config": cfg_name,
                    "threshold": thr, **stats,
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
                    "vs_phase6_pct": round(
                        perf["cumulative_return_pct"] - PHASE6_BASELINE_PCT, 3),
                    "exit_reasons": json.dumps(perf["exit_reasons"]),
                })
                s = sweep_rows[-1]
                logger.info("[%s] %s/%-22s thr=%.2f trades=%3d ret=%+7.2f%% "
                            "(P6 %+6.2f) win=%5.1f%% PF=%s hold=%5.1fd DD=%6.2f%%",
                            tf, name, cfg_name, thr, s["num_trades"],
                            s["cumulative_return_pct"], PHASE6_BASELINE_PCT,
                            s["win_rate_pct"], s["profit_factor"],
                            s["avg_holding_days"], s["max_drawdown_pct"])
                if args.save_trades and thr == args.thresholds[-1]:
                    pd.DataFrame(trades).to_csv(
                        Path(args.outdir) / f"trades_{tf}_{name}_{cfg_name}.csv",
                        index=False)
                    curve.to_csv(
                        Path(args.outdir) / f"equity_{tf}_{name}_{cfg_name}.csv",
                        index=False)

    return {"timeframe": tf, "models": model_rows, "sweep": sweep_rows,
            "importance": importance_rows, "n_features": len(feats),
            "runtime_seconds": round(time.time() - t0, 1),
            "split": {"train": len(tr_i), "valid": len(va_i), "test": len(te_i)}}

def print_report(runs, sweep, args):
    print("\n" + "=" * 152)
    print("  PHASE 7 - ADAPTIVE SWING STRATEGY (dynamic exits, no mandatory time exit)")
    print("=" * 152)
    for r in runs:
        print(f"\n  [{r['timeframe'].upper()}] split {r['split']} | "
              f"{r['n_features']} features | runtime {r['runtime_seconds']}s")
        print(pd.DataFrame(r["models"])[
            ["model", "rows_train", "rows_test", "n_features",
             "directional_accuracy_pct", "direction_head_accuracy_pct",
             "mae", "rmse", "r2", "fit_seconds"]].to_string(index=False))

    print("-" * 152)
    print("  ABLATION - return / win rate / profit factor / holding period / drawdown")
    cols = ["timeframe", "model", "config", "threshold", "num_trades",
            "cumulative_return_pct", "vs_phase6_pct", "win_rate_pct",
            "profit_factor", "avg_holding_days", "max_drawdown_pct", "sharpe",
            "total_fees"]
    print(sweep[[c for c in cols if c in sweep.columns]].to_string(index=False))

    print("-" * 152)
    print(f"  Phase 6 baseline (1d / xgboost / thr 0.70) : {PHASE6_BASELINE_PCT:+.3f} %")
    print(f"  Costs: round-trip fee {100 * 2 * args.fee_per_side:.2f} % | "
          f"max {args.max_positions} positions | capital {args.initial_equity:,.0f}")
    print(f"  Dynamic exits: ATR stop x{args.sl_atr} | ATR target x{args.tp_atr} "
          f"({'hard' if args.tp_mode == 'hard' else 'soft -> trail'}) | "
          f"Chandelier trail x{args.trail_atr} | reversal thr {args.reversal_thr} | "
          f"peak thr {args.peak_score_thr} | valley boost x{args.valley_boost}")
    print("  No bar-count / clock-based exit is used anywhere in this engine.")

    if not sweep.empty:
        best = sweep.loc[sweep["cumulative_return_pct"].idxmax()]
        ctrl = sweep[(sweep["config"] == "phase6_fixed")
                     & (sweep["model"] == best["model"])
                     & (sweep["threshold"] == best["threshold"])]
        c = float(ctrl["cumulative_return_pct"].iloc[0]) if len(ctrl) else float("nan")
        print("-" * 152)
        print(f"  BEST: {best['timeframe']} / {best['model']} / {best['config']} "
              f"@ p>={best['threshold']:.2f}")
        print(f"        cumulative return {best['cumulative_return_pct']:+.3f} %  "
              f"(vs Phase-6 {PHASE6_BASELINE_PCT:+.3f} % -> "
              f"{best['cumulative_return_pct'] - PHASE6_BASELINE_PCT:+.3f} pp ; "
              f"vs same-config control {c:+.3f} % -> "
              f"{best['cumulative_return_pct'] - c:+.3f} pp)")
        print(f"        win rate {best['win_rate_pct']:.2f} % | "
              f"profit factor {best['profit_factor']} | "
              f"avg hold {best['avg_holding_days']} d | "
              f"max DD {best['max_drawdown_pct']:.2f} % | "
              f"Sharpe {best['sharpe']} | fees {best['total_fees']:,.0f}")
        print(f"        exit mix: {best['exit_reasons']}")
    print("=" * 152 + "\n")


def build_arg_parser():
    ap = argparse.ArgumentParser(
        description="Phase 7 adaptive swing strategy with dynamic exits.")
    ap.add_argument("--timeframes", default="1d")
    ap.add_argument("--data", default=None)
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--models", default="lightgbm,xgboost")
    ap.add_argument("--thresholds", default="0.55,0.60,0.65,0.70,0.75")
    ap.add_argument("--fee-per-side", type=float, default=0.00625)
    ap.add_argument("--max-positions", type=int, default=5)
    ap.add_argument("--risk-fraction", type=float, default=0.8)
    ap.add_argument("--initial-equity", type=float, default=100000.0)
    ap.add_argument("--allow-short", action="store_true")
    ap.add_argument("--stop-loss", type=float, default=0.02)    # Phase-6 control
    ap.add_argument("--take-profit", type=float, default=0.06)  # Phase-6 control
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
    ap.add_argument("--trials", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--save-trades", action="store_true")
    return ap


def main(argv=None):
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
    sweep_df.to_csv(outdir / "phase7_performance.csv", index=False)
    if imps:
        pd.DataFrame(imps).to_csv(outdir / "phase7_feature_importance.csv",
                                  index=False)
    (outdir / "phase7_metrics.json").write_text(
        json.dumps({"runs": [{k: v for k, v in r.items() if k != "importance"}
                             for r in runs],
                    "sweep": sweeps, "config": vars(args),
                    "phase6_baseline_pct": PHASE6_BASELINE_PCT},
                   indent=2, default=str), encoding="utf-8")
    print_report(runs, sweep_df, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())