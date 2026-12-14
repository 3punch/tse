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

    Returns 0.0 when the tick cannot be *inferred* rather than raising: a single
    price, or a series where every price is the same, carries no tick
    information at all. That happens routinely for a symbol that printed only
    one price in a session, and it is not an error -- so the caller gets 0.0 and
    decides (BLUEPRINT: `infer_tick -> float ... sanity-checked`).

    Non-integer prices DO raise: there the tick cannot be inferred *safely*,
    because a float price means the series is not raw rial (G13).
    """
    arr = np.asarray(prices, dtype=float)
    if arr.size == 0:
        return 0.0
    rounded = np.round(arr)
    if np.max(np.abs(arr - rounded)) > 1e-6:
        raise ValueError("prices are not integer rial values; tick is ambiguous")
    uniq = np.unique(rounded.astype(np.int64))
    diffs = np.diff(uniq)
    diffs = diffs[diffs > 0]
    if diffs.size == 0:
        return 0.0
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
    (None, falsy or NaN means open-ended), symbol ('*' matches all) and
    band_pct. Rows are applied in order; a later matching row wins.

    Accepts a list of dicts *or* a pandas DataFrame: iterating a DataFrame
    yields its column *names* (strings), not rows, so the records are taken
    from `to_dict("records")` when one is passed. Without that, `row["start_date"]`
    indexes a string and raises TypeError -- which is exactly what happened.
    """
    if overrides is None:
        return default
    # DataFrame -> list of per-row dicts. Duck-typed so pandas stays optional.
    if hasattr(overrides, "to_dict") and hasattr(overrides, "columns"):
        records = overrides.to_dict("records")
    else:
        records = list(overrides)

    result = default
    for row in records:
        start = row["start_date"]
        end = row.get("end_date")
        if date < start:
            continue
        # `end and ...` alone is wrong for NaT/NaN: both are truthy-looking in
        # some paths and neither compares to a date. Test for a real value.
        if end is not None and not _is_missing(end) and date > end:
            continue
        sym = row["symbol"]
        if sym != "*" and sym != symbol:
            continue
        result = float(row["band_pct"])
    return result


def _is_missing(value: object) -> bool:
    """True for NaN / NaT / pandas NA -- 'no end date', not 'end at NaN'."""
    if value is None:
        return True
    try:
        return bool(value != value)          # NaN and NaT are both != themselves
    except (TypeError, ValueError):
        return False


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
    side: Side | str,
    instrument_class: str,
    value: float,
    cfg: Config,
    cost_mult: float = 1.0,
) -> float:
    """Fee in rial on a traded `value` (rial). Half-spreads are the caller's job.

    `side` accepts "buy"/"sell" in either case. An unknown instrument class
    raises ValueError: `getattr` used to do it implicitly, which let a typo
    such as "stocks" fail with a confusing AttributeError.
    """
    side = str(side).lower()
    if side not in ("buy", "sell"):
        raise ValueError(f"unknown side: {side!r}")
    schedule = getattr(cfg.tse.fees, instrument_class, None)
    if schedule is None:
        raise ValueError(f"unknown instrument_class: {instrument_class!r}")
    rate = schedule.buy if side == "buy" else schedule.sell
    return float(rate * value * cost_mult)


def rotation_hurdle(cfg: Config) -> float:
    """Gold fund -> stock -> gold fund fee hurdle plus stock slippage (§6, §8.3).

    Same definition as `tsegold.config.rotation_hurdle`.
    """
    from tsegold.config import rotation_hurdle as _rh

    return _rh(cfg)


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