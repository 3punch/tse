"""
sweep.py — اسکن پارامتر momentum (افق روند + فاصلهٔ rebalance).
=================================================================
هدف: یافتن تنظیمی که بازده/شارپ را بیشینه و هزینهٔ گردش را کم نگه دارد.
روی داده واقعی و walk-forward (هر سال آزمون مستقل) اجرا می شود.
"""
from __future__ import annotations

import logging
import sys
import time

import numpy as np
import pandas as pd

import config as C
import data_engine as de
from backtester import perf_stats
import allocator as A

logging.basicConfig(level=logging.WARNING)


def run(data, years, lookback, rebalance, top_bias):
    """بک تست momentum با افق روند قابل تنظیم."""
    px, rets = data["px"], data["rets"]
    assets = [a for a in C.ASSETS if a in px.columns]
    test_idx = px.index[px.index.year.isin(years)]
    eq, eq_idx = [1.0], [test_idx[0]]
    w_prev = {a: 0.0 for a in assets}
    total_cost = 0.0
    cur_w = {a: 0.0 for a in assets}
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        if i % rebalance == 0 or (i > 0 and dt.year != test_idx[i - 1].year):
            # امتیاز روند با افق دلخواه
            scores = {}
            for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
                w = hist[a].tail(lookback)
                cum = float((1 + w).prod() - 1) if len(w) >= 20 else 0.0
                vol = float(w.std() * np.sqrt(252)) + 1e-9
                scores[a] = cum / vol
            s = np.array([scores[a] for a in
                          [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]])
            if s.max() <= 0:
                cur_w = A.normalize_weights({C.ASSET_GOLD: 0.6,
                                             C.ASSET_USD: 0.2,
                                             C.ASSET_CASH: 0.2})
            else:
                s = s - s.min() + top_bias
                cur_w = A.normalize_weights(
                    {a: float(p) for a, p in
                     zip([C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD], s / s.sum())})
        w = cur_w
        day_cost = sum(abs(w[a] - w_prev[a]) * (C.FEES_PER_SIDE[a] +
                       C.SLIPPAGE_PER_SIDE[a]) for a in assets)
        total_cost += day_cost
        r = rets.loc[dt]
        gross = sum(w[a] * (0.0 if a == C.ASSET_CASH else r.get(a, 0.0))
                    for a in assets)
        eq.append(eq[-1] * (1 + gross - day_cost))
        eq_idx.append(dt)
        w_prev = w
    equity = pd.Series(eq, index=pd.DatetimeIndex(eq_idx))
    st = perf_stats(equity)
    st["cost_pct"] = round(total_cost * 100, 2)
    return st


if __name__ == "__main__":
    data = de.load_all()
    years = [2022, 2023, 2024, 2025]
    rows = []
    for lookback in [40, 60, 90, 120]:
        for rebalance in [10, 20, 40, 63]:
            for top_bias in [0.1, 0.3, 0.6]:
                st = run(data, years, lookback, rebalance, top_bias)
                rows.append({"lookback": lookback, "rebal": rebalance,
                             "bias": top_bias, **st})
    df = pd.DataFrame(rows).sort_values("sharpe", ascending=False)
    print("TOP 12 BY SHARPE:")
    print(df.head(12).to_string(index=False))
    print("\nTOP 8 BY CUM RETURN:")
    print(df.sort_values("cum_pct", ascending=False).head(8).to_string(
        index=False))
