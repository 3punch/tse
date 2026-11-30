"""Pure TSE market-rule functions (BLUEPRINT §6, §8.9, task P0.2).

Depends only on numpy and the standard library. Prices are rial. Fees and
slippage are fractions of traded value (G8). Band percentages are fractions
(0.03 = 3%).

Bars for `fill_order` are a mapping of equal-length 1-D numpy arrays with keys
`high`, `low`, `close`, `value` (traded rial value per 5-minute bar).
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

if TYPE_CHECKING:  # pragma: no cover - typing only
    from tsegold.config import Config

Side = Literal["buy", "sell"]


def band_limits(
    ref_price: float, band_pct: float, tick: float, eps: float = 1e-9
) -> tuple[float, float]:
    """Damaneh Nosan limits (rial), rounded inward to the tick (§6, §8.1).

    `ref_price` is the previous closing/reference price. Units: rial.
    `band_pct` is a fraction. Returns (lo, hi).
    """
    if tick <= 0:
        raise ValueError("tick must be positive")
    if ref_price <= 0:
        raise ValueError("ref_price must be positive")
    hi = math.floor(ref_price * (1 + band_pct) / tick + eps) * tick
    lo = math.ceil(ref_price * (1 - band_pct) / tick - eps) * tick
    return float(lo), float(hi)


def infer_tick(prices: Sequence[float] | np.ndarray) -> float:
    """Infer the price tick (rial) as the gcd of positive price differences.

    Prices must be integer rial values (within 1e-6). Raises ValueError
    otherwise, because a non-integer price means the tick cannot be inferred
    safely (G13).
    """
    arr = np.asarray(prices, dtype=float)
    if arr.size == 0:
        raise ValueError("no prices to infer tick from")
    rounded = np.round(arr)
    if np.max(np.abs(arr - rounded)) > 1e-6:
        raise ValueError("prices are not integer rial values; tick is ambiguous")
    uniq = np.unique(rounded.astype(np.int64))
    diffs = np.diff(uniq)
    diffs = diffs[diffs > 0]
    if diffs.size == 0:
        raise ValueError("need at least two distinct prices to infer tick")
    g = int(diffs[0])
    for d in diffs[1:]:
        g = math.gcd(g, int(d))
    return float(g)


def band_pct_for(
    date: dt.date,
    symbol: str,
    overrides: Sequence[Mapping[str, Any]],
    default: float,
) -> float:
    """Band percentage in force on `date` for `symbol` (§6).

    `overrides` is a sequence of records with keys start_date, end_date
    (None or falsy means open-ended), symbol ('*' matches all) and band_pct.
    Rows are applied in order; a later matching row wins.
    """
    result = default
    for row in overrides:
        start = row["start_date"]
        end = row.get("end_date")
        if date < start:
            continue
        if end and date > end:
            continue
        sym = row["symbol"]
        if sym != "*" and sym != symbol:
            continue
        result = float(row["band_pct"])
    return result


def lock_flags(
    low: np.ndarray,
    high: np.ndarray,
    lo: float,
    hi: float,
    tol: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Whole-bar limit detection (§8.9 reference code).

    up: the bar's low sits at the upper limit (within tol rial).
    down: the bar's high sits at the lower limit (within tol rial).
    A bar that merely touches a limit is not pinned unless its whole range does.
    """
    low = np.asarray(low, dtype=float)
    high = np.asarray(high, dtype=float)
    up = low >= hi - tol
    down = high <= lo + tol
    return up, down


def fee(
    side: Side,
    instrument_class: str,
    value: float,
    cfg: Config,
    cost_mult: float = 1.0,
) -> float:
    """Fee in rial on a traded `value` (rial). Half-spreads are the caller's job."""
    schedule = getattr(cfg.tse.fees, instrument_class)
    rate = schedule.buy if side == "buy" else schedule.sell
    return float(rate * value * cost_mult)


def rotation_hurdle(cfg: Config) -> float:
    """Gold fund -> stock -> gold fund fee hurdle plus stock slippage (§6, §8.3).

    Same definition as `tsegold.config.rotation_hurdle`.
    """
    from tsegold.config import rotation_hurdle as _rh

    return _rh(cfg)


def fill_order(
    side: Side,
    order_value: float,
    bars: Mapping[str, np.ndarray],
    lo: float,
    hi: float,
    cfg: Config,
    *,
    tick: float,
) -> tuple[list[dict[str, float | int]], float]:
    """Fill model of §8.9 for one order on one symbol and session.

    Walks the bars of the execution window in order, starting `latency_bars`
    bars in. A bar pinned against the order side (BUY at the upper limit,
    SELL at the lower limit, within `lock_tolerance_ticks * tick`) is skipped.
    Each bar fills at most `participation_cap * fill_mult * value` rial.

    Returns (slices, unfilled_value). Each slice is a dict with keys bar_index,
    take (rial), price (rial), fee (rial), slip (fraction).
    """
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    if order_value < 0:
        raise ValueError("order_value must be non-negative")
    high = np.asarray(bars["high"], dtype=float)
    low = np.asarray(bars["low"], dtype=float)
    close = np.asarray(bars["close"], dtype=float)
    value = np.asarray(bars["value"], dtype=float)
    n = high.shape[0]
    if not (low.shape[0] == close.shape[0] == value.shape[0] == n):
        raise ValueError("bar arrays must have equal length")

    pess = cfg.backtest.pessimism
    cap = cfg.tse.participation_cap * pess.fill_mult
    tol = cfg.tse.lock_tolerance_ticks * tick
    base = cfg.tse.slippage.base_bps / 1e4
    coef = cfg.tse.slippage.range_coef
    stock_fees = cfg.tse.fees.stock
    fee_rate = stock_fees.buy if side == "buy" else stock_fees.sell
    cost_mult = pess.cost_mult

    remaining = float(order_value)
    slices: list[dict[str, float | int]] = []
    start = pess.latency_bars
    for b in range(start, n):
        if remaining <= 0:
            break
        v = value[b]
        if v <= 0 or not math.isfinite(v):
            continue
        if side == "buy" and low[b] >= hi - tol:
            continue
        if side == "sell" and high[b] <= lo + tol:
            continue
        capacity = cap * v
        take = min(remaining, capacity)
        tp = (high[b] + low[b] + close[b]) / 3.0
        ratio = take / capacity
        rng = (high[b] - low[b]) / close[b] if close[b] > 0 else 0.0
        slip = base + coef * rng * ratio
        price = tp * (1 + slip) if side == "buy" else tp * (1 - slip)
        price = min(max(price, lo), hi)
        slices.append(
            {
                "bar_index": b,
                "take": float(take),
                "price": float(price),
                "fee": float(fee_rate * take * cost_mult),
                "slip": float(slip),
            }
        )
        remaining -= take
    return slices, float(max(remaining, 0.0))
