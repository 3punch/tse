"""TSE market rules (P0.2) — pure functions, numpy + stdlib only.

BLUEPRINT.md §2, §5 (tse block), §6, §8.9.

band_limits, infer_tick, band_pct_for, lock_flags, fee,
rotation_hurdle, fill_order.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def band_limits(ref_price, band_pct, tick, eps=1e-9):
    """Price band [lo, hi] rounded inward to the tick.

    hi = floor(ref_price * (1 + band_pct) / tick + eps) * tick
    lo = ceil(ref_price * (1 - band_pct) / tick - eps) * tick

    eps guards against float error when ref_price*(1±band_pct) is exactly on a tick.
    """
    hi = np.floor(ref_price * (1.0 + band_pct) / tick + eps) * tick
    lo = np.ceil(ref_price * (1.0 - band_pct) / tick - eps) * tick
    return float(lo), float(hi)


def infer_tick(prices):
    """GCD of positive price differences, sanity-checked.

    Returns 0.0 when fewer than 2 distinct positive differences exist.
    """
    prices = np.asarray(prices, dtype=float)
    if len(prices) < 2:
        return 0.0
    diffs = np.diff(np.sort(prices))
    pos = diffs[diffs > 0]
    if len(pos) == 0:
        return 0.0
    g = float(pos[0])
    for d in pos[1:]:
        g = _gcd(g, float(d))
    return g


def _gcd(a: float, b: float) -> float:
    while b > 1e-9:
        a, b = b, a - b * int(a / b)
    return a


def band_pct_for(date, symbol, overrides_df, default):
    """Band pct for a (date, symbol) from an overrides table.

    Rules:
      - '*' wildcard rows match any symbol.
      - Open-ended end_date (None or NaT) means "no end".
      - Later rows (by start_date) win when multiple match.
      - Returns `default` when no row matches.
    """
    if overrides_df is None or len(overrides_df) == 0:
        return default

    df = overrides_df.copy()
    df["start_date"] = pd.to_datetime(df["start_date"])
    df["end_date"] = pd.to_datetime(df["end_date"])

    d = pd.Timestamp(date)
    candidates = []

    for _, row in df.iterrows():
        sym_match = row["symbol"] == "*" or row["symbol"] == symbol
        start_ok = d >= row["start_date"]
        end_ok = pd.isna(row["end_date"]) or d <= row["end_date"]
        if sym_match and start_ok and end_ok:
            candidates.append((row["start_date"], float(row["band_pct"])))

    if not candidates:
        return default

    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def lock_flags(low, high, lo, hi, tol):
    """Vectorised limit-lock detection.

    up  = low >= hi - tol   (whole bar printed at the upper limit)
    down = high <= lo + tol (whole bar printed at the lower limit)
    """
    low = np.asarray(low)
    high = np.asarray(high)
    lo = np.asarray(lo)
    hi = np.asarray(hi)
    up = low >= hi - tol
    down = high <= lo + tol
    return up, down


def fee(side, instrument_class, value, cfg):
    """Fee for a trade: fraction of traded value from cfg.tse.fees.

    side: "BUY" or "SELL". instrument_class: "stock", "fund",
    "gold_coin_or_gram", "usd". Unknown class raises ValueError.
    """
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError(f"unknown side: {side!r}")

    fee_schedule = cfg.tse.fees
    if instrument_class == "stock":
        rate = fee_schedule.stock.buy if side == "BUY" else fee_schedule.stock.sell
    elif instrument_class == "fund":
        rate = fee_schedule.fund.buy if side == "BUY" else fee_schedule.fund.sell
    elif instrument_class == "gold_coin_or_gram":
        rate = (
            fee_schedule.gold_coin_or_gram.buy
            if side == "BUY"
            else fee_schedule.gold_coin_or_gram.sell
        )
    elif instrument_class == "usd":
        rate = fee_schedule.usd.buy if side == "BUY" else fee_schedule.usd.sell
    else:
        raise ValueError(f"unknown instrument_class: {instrument_class!r}")

    return rate * value


def rotation_hurdle(cfg):
    """Gold vehicle -> stock -> gold vehicle fees plus two stock-side
    slippage terms (§8.3).

    Equals fund.sell + stock.buy + stock.sell + fund.buy
    + 2 * (slippage.base_bps / 1e4).
    """
    return (
        cfg.tse.fees.fund.sell
        + cfg.tse.fees.stock.buy
        + cfg.tse.fees.stock.sell
        + cfg.tse.fees.fund.buy
        + 2.0 * (cfg.tse.slippage.base_bps / 1e4)
    )


def fill_order(side, order_value, bars, lo, hi, cfg):
    """Fill model per §8.9: slice an order across 5-minute bars of the
    execution window.

    Parameters
    ----------
    side : "BUY" or "SELL"
    order_value : rial, positive
    bars : list of dicts, each with keys high, low, close, value
    lo, hi : band limits for the symbol
    cfg : Config

    Returns
    -------
    slices : list of dicts with keys bar_index, price, value, fee, slippage_cost
    unfilled_value : float, rial remaining after all bars
    """
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError(f"unknown side: {side!r}")

    if order_value <= 0:
        return [], order_value

    latency_bars = cfg.backtest.pessimism.latency_bars
    fill_mult = cfg.backtest.pessimism.fill_mult
    cost_mult = cfg.backtest.pessimism.cost_mult
    participation_cap = cfg.tse.participation_cap
    base_bps = cfg.tse.slippage.base_bps
    range_coef = cfg.tse.slippage.range_coef
    tol = cfg.tse.lock_tolerance_ticks

    remaining = order_value
    slices = []

    for b_idx, bar in enumerate(bars):
        if b_idx < latency_bars:
            continue

        high = bar["high"]
        low = bar["low"]
        close = bar["close"]
        value_b = bar["value"]

        # Pinned against this side: no fill
        if side == "BUY" and low >= hi - tol:
            continue
        if side == "SELL" and high <= lo + tol:
            continue

        if value_b <= 0:
            continue

        # Participation cap on this bar
        cap = participation_cap * fill_mult * value_b
        take = min(remaining, cap)
        if take <= 0:
            continue

        # Slippage: base_bps + range_coef * (high-low)/close * participation_fraction
        participation_frac = take / cap if cap > 0 else 0.0
        slip = (base_bps / 1e4) + range_coef * (
            (high - low) / close
        ) * participation_frac

        # Price: tp_b × (1 ± slip), clipped to [lo, hi]
        tp_b = (high + low + close) / 3.0
        if side == "BUY":
            price = tp_b * (1.0 + slip)
        else:
            price = tp_b * (1.0 - slip)
        price = min(max(price, lo), hi)

        fee_amt = fee(side, "stock", take, cfg) * cost_mult
        slip_cost = slip * take

        slices.append(
            {
                "bar_index": b_idx,
                "price": price,
                "value": take,
                "fee": fee_amt,
                "slippage_cost": slip_cost,
            }
        )

        remaining -= take
        if remaining <= 0:
            break

    unfilled_value = remaining
    return slices, unfilled_value