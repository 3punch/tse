"""
open_exec_rotation.py — AUDIT-ONLY corrected execution variant (Phase 17 final validation).
===========================================================================================
Additive audit file. Does NOT modify or replace any existing strategy file or artifact.

Difference vs rotation_backtest.run_rotation_only (the only change — execution phase):
  * TSE leg: the signal formed at close(T) is executed at the equal-weight basket's
    OPEN price of day T+1 (data: mean of per-stock Open from dataset_1d.parquet,
    same calendar/coverage rules as the close index). The portfolio earns the real
    open(T+1) -> close(T+1) return on execution day and close->close afterwards,
    so the real overnight gap is forfeited by construction. The flat GAP_PENALTY
    is therefore NOT charged for the TSE leg (charging it would double-count).
  * GOLD/USD legs: the source CSVs are close-only (no Open). They keep the original
    close(T+1)-to-close convention + the flat GAP_PENALTY, which remains an
    assumption for those legs and is labeled as such in all outputs.
  * Everything else (signal generation, momentum, MA200, DD-guard, risk overlay,
    fees/slippage, freeze RNG, warm-up) is the same logic, imported from the
    existing modules, with identical parameters.

Output: dict with same keys as run_rotation_only plus "exec_model" metadata.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

import config as C
import rotator
from allocator import momentum_weights, normalize_weights
from backtester import perf_stats

logger = logging.getLogger("trading.openexec")


def build_tse_open_index(close_index: pd.Index) -> pd.Series:
    """Equal-weight basket OPEN price on the same calendar as the TSE close index.

    Mirrors data_engine.load_tse_index: pivot Open, ffill(limit=5) per stock,
    keep rows passing the same >=70% coverage mask as the close index; then
    reindex onto the close calendar and ffill(limit=3). Only backward fills —
    never uses future data.
    """
    d = pd.read_parquet(C.P8_DATASET)
    d["DateTime"] = pd.to_datetime(d["DateTime"])
    o = (d.pivot(index="DateTime", columns="Symbol", values="Open")
           .sort_index().ffill(limit=5))
    c = (d.pivot(index="DateTime", columns="Symbol", values="Close")
           .sort_index().ffill(limit=5))
    cov = c.notna().mean(axis=1)
    o = o.loc[cov >= 0.70]
    idx_open = o.mean(axis=1, skipna=True)
    idx_open = idx_open.reindex(close_index).ffill(limit=3)
    return idx_open.rename("TSE_OPEN")


def run_rotation_only_openexec(data: dict, years: list,
                               open_tse: pd.Series,
                               rebalance: int = C.REBALANCE_DAYS,
                               use_risk: bool = True,
                               use_gold_switch: bool = True,
                               use_ml: bool = False,
                               ma_window: int = 200,
                               execution_delay: int = C.EXECUTION_DELAY,
                               cost_multiplier: float = C.COST_MULTIPLIER,
                               freeze_prob: float = 0.0,
                               freeze_extra_delay: int = 0) -> dict:
    """Same as run_rotation_only but TSE executes at next open (module docstring)."""
    from risk import RiskOverlay
    px, rets = data["px"], data["rets"]
    assets = [a for a in C.ASSETS if a in px.columns]
    test_idx = px.index[px.index.year.isin(years)]
    rng = np.random.default_rng(C.RANDOM_SEED)

    ml_scores = None
    if use_ml:
        from ml_models import walkforward_scores
        ml_scores = walkforward_scores(data["X"], data["y"], years)

    # ---- phase 1: identical causal target weights (unchanged logic) ----
    peak = -np.inf
    warmup_eq = 1.0
    warm = px.index[px.index < test_idx[0]]
    for r in rets.loc[warm, C.ASSET_TSE].tail(250):
        warmup_eq *= (1.0 + r)
        peak = max(peak, warmup_eq)
    peak = max(peak, 1.0)
    running_eq = warmup_eq
    target_w = {}
    cur_base = {a: 1.0 / len(assets) for a in assets}
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        if i % rebalance == 0 or (i > 0 and dt.year != test_idx[i - 1].year):
            cur_base = momentum_weights(hist) if len(hist) > 60 else \
                normalize_weights({a: 1.0 / len(assets) for a in assets})
        w_target = rotator.rotation_weights(
            px[C.ASSET_TSE], hist, cur_base, equity_now=running_eq,
            peak=peak, ml_scores=ml_scores, dt=dt, ma_window=ma_window,
            require_gold_switch=use_gold_switch)
        target_w[dt] = dict(w_target)
        r_day = rets.loc[dt]
        day_gross = sum(w_target[a] * (0.0 if a == C.ASSET_CASH
                        else r_day.get(a, 0.0)) for a in assets)
        running_eq *= (1.0 + day_gross)
        peak = max(peak, running_eq)

    # ---- identical freeze/delay mapping ----
    rebal_events = []
    for i, dt in enumerate(test_idx):
        is_rebal = (i % rebalance == 0 or
                    (i > 0 and dt.year != test_idx[i - 1].year))
        if is_rebal:
            frozen = freeze_prob > 0 and rng.random() < freeze_prob
            eff = execution_delay + (freeze_extra_delay if frozen else 0)
            j = i + eff
            if j < len(test_idx):
                rebal_events.append((j, dt))
    exec_map = {j: dt for j, dt in rebal_events}

    # ---- phase 2: execution with next-open fills for the TSE leg ----
    o_open = open_tse.reindex(test_idx).ffill(limit=3)
    c_idx = px[C.ASSET_TSE].reindex(test_idx).ffill()
    tse_oc = (c_idx / o_open - 1.0)                    # open->close per day
    tse_cc = c_idx.pct_change().fillna(0.0)            # close->close per day

    risk = RiskOverlay() if use_risk else None
    eq = [1.0]
    eq_idx = [test_idx[0]]
    w_prev_raw = None
    total_cost = 0.0
    port_rets = []
    weight_rows = []
    active_sig = test_idx[0]
    for k in range(execution_delay, len(test_idx)):
        exec_dt = test_idx[k]
        if k in exec_map:
            active_sig = exec_map[k]
        w_raw = dict(target_w[active_sig])
        w = dict(w_raw)
        if risk is not None:
            pr = pd.Series(port_rets[-25:])
            w, _ = risk.apply(w, pr, equity_now=eq[-1])
        if w_prev_raw is None:
            change = {a: w_raw[a] for a in assets}
        else:
            change = {a: abs(w_raw[a] - w_prev_raw[a]) for a in assets}
        traded = sum(change.values()) > 0.02
        day_cost = sum((c if c > 0.02 else 0.0) * cost_multiplier *
                       (C.FEES_PER_SIDE[a] + C.SLIPPAGE_PER_SIDE[a])
                       for a, c in change.items())
        # gap penalty only for close-only legs (GOLD/USD); TSE gap is real here
        gap = (sum(w[a] * cost_multiplier * C.GAP_PENALTY[a]
                   for a in assets
                   if a not in (C.ASSET_CASH, C.ASSET_TSE))
               if traded else 0.0)
        total_cost += day_cost + gap
        r_day = rets.loc[exec_dt]
        is_exec_day = (k in exec_map) or (w_prev_raw is None)
        tse_ret = float(tse_oc.loc[exec_dt]) if is_exec_day else \
            float(tse_cc.loc[exec_dt])
        gross = w[C.ASSET_TSE] * tse_ret + sum(
            w[a] * (0.0 if a == C.ASSET_CASH else r_day.get(a, 0.0))
            for a in assets if a != C.ASSET_TSE)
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
                  "cost_multiplier": cost_multiplier,
                  "use_ml": use_ml, "ma_window": ma_window,
                  "gold_switch": use_gold_switch,
                  "exec_model": "TSE at next OPEN (real gap forfeited, no TSE "
                                "gap penalty); GOLD/USD close-only legs keep "
                                "close+flat-gap-penalty (data limitation)"})
    bh_curves, bh = {}, {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a].reindex(test_idx).ffill()
        bh_curves[a] = pd.Series((s / s.iloc[0]).values, index=test_idx)
        bh[a] = perf_stats(bh_curves[a])
    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh, "bh_curves": bh_curves}


