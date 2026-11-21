"""Pure gold-trend timing simulator for the pre-registered M9 study.

No stock data, no fitted model. The signal at session t uses only gold prices
through t; the resulting position applies from t+1. Cash earns zero nominal.
"""

from __future__ import annotations

import math

import pandas as pd


def simulate(gold: pd.Series, *, lookback: int = 60,
             cost_rt: float = 0.0125, sessions_per_year: float = 240.0,
             start: str | None = None) -> dict:
    """Run one fixed-rule gold/cash timing arm.

    `start` restricts evaluation to dates >= start while keeping earlier
    prices available for the warm-up and signal calculation.
    """
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    if cost_rt < 0:
        raise ValueError("cost_rt must be >= 0")
    if gold.empty:
        raise ValueError("gold series is empty")

    g = gold.copy().sort_index()
    if not isinstance(g.index, pd.DatetimeIndex):
        g.index = pd.to_datetime(g.index)
    if g.index.has_duplicates:
        raise ValueError("gold series has duplicate dates")

    price = g.astype(float)
    gold_ret = price.pct_change().fillna(0.0)

    # state_t = position held from t+1. Warm-up holds gold by construction.
    log_trend = pd.Series(float("nan"), index=price.index, dtype=float)
    log_trend.iloc[lookback:] = (
        price.iloc[lookback:].to_numpy() / price.iloc[:-lookback].to_numpy())
    log_trend = pd.Series(
        [math.log(x) if math.isfinite(x) and x > 0 else float("nan")
         for x in log_trend.to_numpy()],
        index=price.index, dtype=float)
    raw_state = (log_trend > 0).astype(int)
    raw_state.iloc[:lookback] = 1                       # warm-up: stay in gold

    if start is not None:
        start_ts = pd.Timestamp(start)
        keep = price.index >= start_ts
        if not keep.any():
            raise ValueError("start is after the end of the series")
        idx = price.index[keep]
    else:
        idx = price.index

    ratio = [1.0]
    switches = 0
    prev_state = 1 if idx[0] == price.index[0] else int(
        raw_state.shift(1).loc[idx[0]])
    for pos, d in enumerate(idx[1:], start=1):
        held = int(raw_state.shift(1).loc[d])
        r = float(gold_ret.loc[d])
        port_ret = r if held == 1 else 0.0
        new_ratio = ratio[-1] * (1 + port_ret) / (1 + r)
        if held != prev_state:
            switches += 1
            new_ratio *= (1 - cost_rt / 2)
        ratio.append(new_ratio)                         # portfolio in gold units
        prev_state = held

    n = len(ratio) - 1                              # number of return intervals
    if n < 1:
        raise ValueError("need at least two evaluated sessions")
    terminal = float(ratio[-1])
    cagr = terminal ** (sessions_per_year / n) - 1 if terminal > 0 else -1.0
    peak = ratio[0]
    mdd = 0.0
    for v in ratio:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return {
        "ok": True,
        "lookback": lookback,
        "sessions": n,
        "start": str(idx[0].date()),
        "end": str(idx[-1].date()),
        "terminal_gold_wealth": round(terminal, 6),
        "cagr_vs_gold": round(float(cagr), 6),
        "max_drawdown": round(float(mdd), 6),
        "switches": switches,
        "switches_per_year": round(switches * sessions_per_year / n, 3),
        "status": "research",
        "verdict": "UNVALIDATED",
    }
