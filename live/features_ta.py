"""Technical features computed from resampled bars — the feature layer (ج).

Everything here answers one question: *what is measurable about this series
right now, on this timeframe?* Nothing here predicts, ranks or recommends. A
feature that cannot be stated as an arithmetic fact does not belong in this file.

Split into three groups, deliberately
-------------------------------------
1. **Level features** — price position within a recent range, distance to the
   moving average, ATR as a share of price. Comparable across symbols because
   each is normalised.
2. **Shape features** — trend strength (ADX split), slope, range compression
   (Bollinger width), which do not scale with price.
3. **Liquidity features** — `flat_share`, `n_traded_bars`, turnover. These exist
   because the audit proved 17-53 % of 5-minute bars are flat. A momentum
   feature computed on top of flat bars is not measuring momentum; it is
   measuring how often the instrument failed to trade. Any consumer that ignores
   these three is reading noise.

NaN policy
----------
Warm-up NaNs are kept, never filled. `fillna(0)` on RSI turns "unknown" into
"neutral", which is a silently wrong claim. Consumers get `None` in JSON and
decide for themselves; `coverage()` reports how much of each column is real.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from live import bars as B


# --------------------------------------------------------------------------
# Primitives — vectorised, no per-row Python loops
# --------------------------------------------------------------------------
def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI.

    Two details that a naive implementation gets wrong on this data:
    * `adjust=False` — Wilder's smoothing is recursive, not an unbiased EMA.
    * a zero average loss means RSI 100, not NaN. A limit-locked run produces
      exactly that, and NaN there would silently delete the strongest signal.
    """
    delta = s.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    avg_loss = loss.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out = out.where(avg_loss > 0, 100.0)
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)
    return out.where(avg_gain.notna() & avg_loss.notna())


def macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(s, fast) - ema(s, slow)
    return pd.DataFrame({"macd": line,
                         "signal": line.ewm(span=signal, adjust=False,
                                            min_periods=signal).mean(),
                         "hist": line - line.ewm(span=signal, adjust=False,
                                                 min_periods=signal).mean()})


def bollinger(s: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(s, n)
    sd = s.rolling(n, min_periods=n).std(ddof=0)
    upper, lower = mid + k * sd, mid - k * sd
    width = (upper - lower) / mid.replace(0, np.nan)
    return pd.DataFrame({"mid": mid, "upper": upper, "lower": lower,
                         "width": width})


def stoch(frame: pd.DataFrame, n: int = 14) -> pd.Series:
    """Stochastic %K, guarded against a zero range.

    On a locked session high == low, so the denominator is 0. The result is
    defined as 50 (no information), not NaN and not 0.
    """
    low_n = frame["Low"].rolling(n, min_periods=n).min()
    high_n = frame["High"].rolling(n, min_periods=n).max()
    span = (high_n - low_n).replace(0, np.nan)
    k = 100 * (frame["Close"] - low_n) / span
    return k.where(span.notna(), 50.0).where(low_n.notna())


def obv(frame: pd.DataFrame) -> pd.Series:
    """On-balance volume: cumulative signed volume."""
    direction = np.sign(frame["Close"].diff()).fillna(0)
    return (direction * frame["Volume"].fillna(0)).cumsum()


def mfi(frame: pd.DataFrame, n: int = 14) -> pd.Series:
    """Money-flow index — volume-weighted RSI, better suited to a thin book."""
    typical = (frame["High"] + frame["Low"] + frame["Close"]) / 3
    flow = typical * frame["Volume"].fillna(0)
    up = flow.where(typical.diff() > 0, 0.0)
    down = flow.where(typical.diff() < 0, 0.0)
    pos = up.rolling(n, min_periods=n).sum()
    neg = down.rolling(n, min_periods=n).sum()
    ratio = pos / neg.replace(0, np.nan)
    out = 100 - 100 / (1 + ratio)
    return out.where(neg > 0, 100.0).where(pos.notna() & neg.notna())



def adjust_for_splits(frame: pd.DataFrame, *, band: float = 0.05) -> pd.DataFrame:
    """Back-adjust Close/Open/High/Low across detected capital increases.

    Why this is in the feature layer and not only in the journal
    -----------------------------------------------------------
    Every return column below (`ret`, `ret_5`, `ret_20`), plus rsi, macd, sma,
    drawdown and bb_pos, is computed from a single price series. A capital
    increase makes that series discontinuous: فملی's 12.5% increase on
    2022-07-26 turns a genuine +1.33% into a reported -11.94% for any window
    spanning it. The screener ranks on `ret_20`, so an unadjusted split does not
    just misreport one number — it moves a symbol up or down a list.

    Adjustment is applied to the OHLC block together, because a lone adjusted
    Close next to a raw High would make the candle lie. Volume is left alone:
    the share count changed, and a "volume in old shares" restatement is a
    different claim than "price is comparable".

    Anything that does not snap to a realistic ratio is untouched. See
    `live/capital_actions.py` for why guessing is not allowed here.
    """
    from live import capital_actions as CA

    if frame.empty:
        return frame
    close = frame["Close"]
    closes = [(str(idx)[:10], float(v)) for idx, v in close.items()]
    moves = CA.scan(closes)
    if not moves:
        return frame

    by_session = {m.session: m.ratio for m in moves if m.is_split}
    if not by_session:
        return frame

    # Cumulative factor walking backwards, same convention as CA.adjust.
    factors, factor = [], 1.0
    for idx in reversed(frame.index):
        factors.append((idx, factor))
        key = str(idx)[:10]
        if key in by_session:
            factor *= by_session[key]
    factors.reverse()

    out = frame.copy()
    scale = pd.Series({idx: f for idx, f in factors}, dtype="float64")
    for col in ("Open", "High", "Low", "Close"):
        if col in out.columns:
            out[col] = out[col] * scale.values
    return out


# --------------------------------------------------------------------------
# The feature frame
# --------------------------------------------------------------------------
def compute(frame: pd.DataFrame, *, band: float = 0.05) -> pd.DataFrame:
    """Attach the feature columns to a resampled frame.

    `frame` is the output of `bars.resample(...)`, so it is already
    session-clean and carries `flat_share` / `n_traded_bars`.
    """
    if frame.empty:
        return frame.copy()
    f = adjust_for_splits(frame, band=band)
    close, high, low = f["Close"], f["High"], f["Low"]

    # --- level -----------------------------------------------------------
    sma20 = sma(close, 20)
    sma50 = sma(close, 50)
    f["sma20"] = sma20
    f["sma50"] = sma50
    f["dist_sma20"] = close / sma20 - 1
    f["dist_sma50"] = close / sma50 - 1
    f["sma20_above_50"] = (sma20 > sma50).astype("boolean")

    f["atr14"] = B.atr(f, 14)
    f["atr_pct"] = f["atr14"] / close.replace(0, np.nan)
    f["rsi14"] = rsi(close, 14)
    mac = macd(close)
    f["macd"] = mac["macd"]
    f["macd_hist"] = mac["hist"]
    bb = bollinger(close, 20, 2.0)
    f["bb_width"] = bb["width"]
    f["bb_pos"] = (close - bb["lower"]) / (bb["upper"] - bb["lower"]).replace(0, np.nan)
    f["stoch_k"] = stoch(f, 14)
    f["mfi14"] = mfi(f, 14)

    # --- shape -----------------------------------------------------------
    dmi = B.adx(f, 14)
    f["adx14"] = dmi["adx"]
    f["plus_di"] = dmi["plus_di"]
    f["minus_di"] = dmi["minus_di"]
    f["di_spread"] = dmi["plus_di"] - dmi["minus_di"]

    # slope normalised by price, so symbols at 900 and 90,000 rial compare
    f["slope20"] = (sma20 - sma20.shift(5)) / sma20.shift(5).replace(0, np.nan)

    # position within the recent range: 0 = at the low, 1 = at the high
    low20 = low.rolling(20, min_periods=20).min()
    high20 = high.rolling(20, min_periods=20).max()
    f["range_pos20"] = (close - low20) / (high20 - low20).replace(0, np.nan)

    # --- returns and risk -------------------------------------------------
    f["ret"] = close.pct_change()
    f["ret_5"] = close.pct_change(5)
    f["ret_20"] = close.pct_change(20)
    f["vol20"] = B.realized_vol(f, 20)
    f["drawdown"] = B.drawdown(f)
    f["limit_touch"] = B.limit_touch(f, band=band)

    # Measured on فولاد: 177 of 1,140 sessions (15.5 %) open exactly at the
    # previous close. That is not a flat opening auction — it is the reference
    # price standing in for a trade that had not happened yet. Any gap_open
    # feature silently treats those as "no gap overnight", so the flag is
    # exposed here and counted in `structural_flags`.
    f["open_is_prev_close"] = (
        (f["Open"] - f["Close"].shift(1)).abs() < 1e-9
    ).fillna(False)

    # volume relative to its own recent norm; a single huge day is the signal,
    # and dividing by the mean keeps it comparable across symbols
    vol_ma = f["Volume"].rolling(20, min_periods=20).mean()
    f["volume_ratio20"] = f["Volume"] / vol_ma.replace(0, np.nan)
    f["turnover_value"] = (f["Close"] * f["Volume"]).round(0)
    f["obv"] = obv(f)

    # --- liquidity (pass-through, but named here so consumers see them) ---
    # flat_share and n_traded_bars come from the resampler. Adding a rolling
    # view makes "how illiquid has this been lately" a first-class number.
    f["flat_share20"] = f["flat_share"].rolling(20, min_periods=5).mean()
    f["traded_bar_ratio20"] = ((f["n_traded_bars"] / f["n_bars"].replace(0, np.nan))
                               .rolling(20, min_periods=5).mean())
    return f


LEVEL_COLUMNS = ["sma20", "sma50", "dist_sma20", "dist_sma50", "atr14", "atr_pct",
                 "rsi14", "macd", "macd_hist", "bb_width", "bb_pos", "stoch_k",
                 "mfi14"]
SHAPE_COLUMNS = ["adx14", "plus_di", "minus_di", "di_spread", "slope20",
                 "range_pos20"]
RISK_COLUMNS = ["ret", "ret_5", "ret_20", "vol20", "drawdown", "limit_touch"]
LIQUIDITY_COLUMNS = ["flat_share", "n_traded_bars", "flat_share20",
                     "traded_bar_ratio20", "volume_ratio20"]
STRUCTURAL_COLUMNS = ["open_is_prev_close"]

FEATURE_COLUMNS = (LEVEL_COLUMNS + SHAPE_COLUMNS + RISK_COLUMNS
                   + LIQUIDITY_COLUMNS + STRUCTURAL_COLUMNS)


def latest(frame: pd.DataFrame) -> dict:
    """The most recent complete row, as JSON-ready numbers.

    The last row is often incomplete while the session is still running, so
    `as_of` and `bars_in_bucket` are returned alongside: a caller that wants a
    settled reading can compare `bars_in_bucket` to the expected session length
    instead of hoping.
    """
    if frame.empty:
        return {"ok": False, "error": "no bars"}
    idx = frame.index[-1]
    row = frame.iloc[-1]
    values = {}
    for c in FEATURE_COLUMNS:
        if c not in frame.columns:
            continue
        v = row[c]
        if isinstance(v, (bool, np.bool_)):
            values[c] = bool(v)
        elif pd.isna(v):
            values[c] = None
        else:
            values[c] = round(float(v), 6)
    return {
        "ok": True,
        "as_of": pd.Timestamp(idx).strftime("%Y-%m-%d"),
        "close": round(float(row["Close"]), 2),
        "bars_in_bucket": int(row["n_bars"]),
        "traded_bars_in_bucket": int(row["n_traded_bars"]),
        "features": values,
    }


def coverage(frame: pd.DataFrame) -> dict:
    """Share of non-NaN values per feature.

    Reported next to any feature dump so a consumer can tell an all-NaN column
    (warm-up never completed, or the symbol is too short) from a real one. The
    project has been burned before by features that were silent constants.
    """
    if frame.empty:
        return {}
    out = {}
    for c in FEATURE_COLUMNS:
        if c in frame.columns:
            out[c] = round(float(frame[c].notna().mean()), 4)
    return out


def summary(frame: pd.DataFrame) -> dict:
    """One-screen description of a symbol's current state on this timeframe."""
    if frame.empty:
        return {"ok": False, "error": "no bars"}
    last = latest(frame)
    f = frame
    def _last(col):
        if col not in f.columns:
            return None
        v = f[col].iloc[-1]
        return None if pd.isna(v) else round(float(v), 6)

    rsi_v = _last("rsi14")
    adx_v = _last("adx14")
    trend = "unknown"
    if adx_v is not None:
        trend = ("strong" if adx_v >= 25 else "weak" if adx_v >= 15 else "none")
    position = "unknown"
    if rsi_v is not None:
        position = ("overbought" if rsi_v >= 70 else
                    "oversold" if rsi_v <= 30 else "middle")
    return {
        "ok": True,
        "as_of": last["as_of"],
        "close": last["close"],
        "trend_strength": trend,
        "adx14": adx_v,
        "rsi_position": position,
        "rsi14": rsi_v,
        "range_pos20": _last("range_pos20"),
        "drawdown": _last("drawdown"),
        "vol20": _last("vol20"),
        "liquidity": {
            "flat_share": _last("flat_share"),
            "flat_share20": _last("flat_share20"),
            "traded_bar_ratio20": _last("traded_bar_ratio20"),
        },
        "structural": {
            "open_is_prev_close_share": (
                round(float(f["open_is_prev_close"].mean()), 4)
                if "open_is_prev_close" in f.columns else None),
        },
        "sessions": int(len(f)),
        "notice": ("اندیکاتور ها توصیف وضعیت اند، نه سیگنال خرید یا فروش."),
    }
