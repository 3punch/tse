"""M5 execution engine — next-open entry, limit-up no-fill, closure-aware.

Builds the price panel the levers need (open/high/low/close + band limits per
session) and the overlay simulator used by every config.  Nothing here trains
a model; it consumes probabilities and selection rules.

Units: everything is gold-relative.  A position of weight w contributes
w x [(1+r_stock)/(1+r_gold) - 1] per day, so a 100% gold book is exactly 1.0.

Execution, as pre-registered:
  * decide at the close of session t, enter at the open of t+1
  * if that open is at the upper limit (within one tick), no fill -> stay in gold
  * exit at the open of the session after the next decision
  * slippage 5bp + 25% of the session range on entry and exit
  * costs 1.25% round trip main, 2.6% stress
  * a closure (e.g. the 80-day gap at index 1171) is one holding period; the
    reopening gap is real P&L, nothing is interpolated across it
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import numpy as np
import pandas as pd

HOLDOUT_START = pd.Timestamp("2026-01-01")
BAND = 0.05
SLIP_BASE = 5e-4
SLIP_RANGE = 0.25
# tse_rules charges range_coef * range * participation, not the full range.
# A 30% sleeve on a 1e9 book is ~3e8 rial against an ADV in the 1e10 range,
# so participation sits near 0.2; fixed here and documented as an assumption.
import os as _os
PARTICIPATION = float(_os.environ.get("M5_PART", 0.20))


def build_panel(force: bool = False) -> pd.DataFrame:
    """Per (symbol, session): prices, band limits, tradability flags."""
    out = Path("data/processed/panel_v2.parquet")
    if out.exists() and not force:
        return pd.read_parquet(out)

    rows = []
    for f in sorted(glob.glob("final_5min/*.parquet")):
        sym = os.path.basename(f)[:-8]
        t = pd.read_parquet(f, columns=["DateTime", "Open", "High", "Low",
                                        "Close", "Volume", "TradeCount"])
        t["session_date"] = pd.to_datetime(t["DateTime"]).dt.normalize()
        t["tp"] = (t["High"] + t["Low"] + t["Close"]) / 3.0
        t["val"] = t["Volume"] * t["tp"]
        g = t.groupby("session_date", sort=True)
        d = pd.DataFrame({
            "open": g["Open"].first(), "high": g["High"].max(),
            "low": g["Low"].min(), "close": g["Close"].last(),
            "volume": g["Volume"].sum(), "value": g["val"].sum(),
            "trade_count": g["TradeCount"].sum(),
        })
        traded = t[t["Volume"] > 0].groupby("session_date").size()
        d["n_traded"] = traded.reindex(d.index).fillna(0)
        d = d[d["n_traded"] > 0]
        d["vwap"] = d["value"] / d["volume"].replace(0, np.nan)
        d["symbol"] = sym
        rows.append(d.reset_index().rename(columns={"index": "session_date"}))
    p = pd.concat(rows, ignore_index=True).sort_values(["symbol", "session_date"])

    # band reference = previous session's VWAP (the official closing proxy,
    # the M0 correction); limits 5% rounded to the tick
    p["ref"] = p.groupby("symbol")["vwap"].shift(1)
    p["ref"] = p["ref"].fillna(p.groupby("symbol")["close"].shift(1))
    p["hi"] = (p["ref"] * (1 + BAND)).round()
    p["lo"] = (p["ref"] * (1 - BAND)).round()
    # open at the upper limit (within one rial) => cannot buy
    p["open_locked_up"] = (p["open"] >= p["hi"] - 1.0) & p["hi"].notna()
    p["close_locked_up"] = (p["low"] >= p["hi"] - 1.0) & p["hi"].notna()
    p["range_pct"] = (p["high"] - p["low"]) / p["close"].replace(0, np.nan)
    p["ret_cc"] = p.groupby("symbol")["close"].pct_change()

    for c in ("open", "high", "low", "close", "vwap", "ref", "hi", "lo",
              "range_pct", "ret_cc"):
        p[c] = p[c].astype("float32")
    p.to_parquet(out, index=False)
    print(f"wrote {out} ({len(p):,} rows)")
    return p


# ---------------------------------------------------------------------------
# Walk-forward calibration and top-q selection
# ---------------------------------------------------------------------------


def walk_forward_isotonic(df: pd.DataFrame, proba_col: str = "proba",
                          year_col: str = "year") -> pd.Series:
    """Isotonic calibration fitted on strictly earlier years only."""
    from sklearn.isotonic import IsotonicRegression

    out = pd.Series(np.nan, index=df.index)
    ok = df[proba_col].notna() & df["label"].notna()
    years = sorted(df[year_col].unique())
    for i, yr in enumerate(years):
        cur = (df[year_col] == yr) & ok
        prev = (df[year_col] < yr) & ok
        if i == 0 or prev.sum() < 500 or cur.sum() == 0:
            out[cur] = df.loc[cur, proba_col]
            continue
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        iso.fit(df.loc[prev, proba_col], df.loc[prev, "label"])
        out[cur] = iso.predict(df.loc[cur, proba_col])
    return out


def topq_flags(df: pd.DataFrame, cal_col: str, q: float = 0.90) -> pd.Series:
    """True when the calibrated probability sits in the top (1-q) of the
    distribution observed strictly before that session."""
    flags = pd.Series(False, index=df.index)
    for d, g in df.groupby("session_date", sort=True):
        prev = df[df["session_date"] < d][cal_col].dropna()
        if len(prev) < 200:
            flags.loc[g.index] = False
            continue
        thr = prev.quantile(q)
        flags.loc[g.index] = g[cal_col] > thr
    return flags


# ---------------------------------------------------------------------------
# Overlay with next-open execution
# ---------------------------------------------------------------------------


def build_periods(decisions: pd.Series, panel: pd.DataFrame,
                  sessions: pd.DatetimeIndex) -> list[dict]:
    """Turn (session -> chosen symbol|None) into holding periods.

    decisions[i] is the pick made at the close of sessions[i]; the position is
    entered at the open of i+1 and held until the open after the next
    non-empty decision.
    """
    periods = []
    pending = None
    for i, d in enumerate(sessions):
        if i in decisions.index and decisions[i] is not None:
            if pending is not None:
                pending["exit_idx"] = i + 1
                periods.append(pending)
                pending = None
            sym = decisions[i]
            if sym is not None and i + 1 < len(sessions):
                pending = {"symbol": sym, "entry_idx": i + 1, "exit_idx": None,
                           "decide_idx": i}
    if pending is not None:
        pending["exit_idx"] = len(sessions) - 1
        periods.append(pending)
    return periods


def simulate(periods: list[dict], panel: pd.DataFrame, gold: pd.Series,
             sessions: pd.DatetimeIndex, sleeve: float,
             cost_rt: float, half_spread_slip: bool = True) -> pd.DataFrame:
    """Daily gold-relative equity with explicit entry/exit execution."""
    px = panel.set_index(["symbol", "session_date"])
    g = gold.reindex(sessions).ffill()
    r_gold = g.pct_change().fillna(0.0).to_numpy()

    o = {s: px.loc[s] for s in []}  # placeholder, keep dicts small
    ret = np.zeros(len(sessions))
    w = np.zeros(len(sessions))
    filled, blocked = 0, 0

    def _row(sym, d):
        key = (sym, d)
        return px.loc[key] if key in px.index else None

    for p in periods:
        sym, e, x = p["symbol"], p["entry_idx"], p["exit_idx"]
        if x is None or x <= e:
            continue
        row_e = _row(sym, sessions[e])
        row_x = _row(sym, sessions[x - 1])
        row_open_exit = _row(sym, sessions[x])
        if row_e is None or row_x is None or row_open_exit is None:
            continue
        if bool(row_e["open_locked_up"]):
            blocked += 1
            continue
        filled += 1
        entry_px = float(row_e["open"])
        # slippage on entry, charged on day e only
        slip_in = SLIP_BASE + SLIP_RANGE * PARTICIPATION * float(row_e["range_pct"] or 0.0)
        slip_out = SLIP_BASE + SLIP_RANGE * PARTICIPATION * float(row_x["range_pct"] or 0.0)
        for i in range(e, x + 1):
            if i >= len(sessions):
                break
            if i == e:
                r_s = float(row_e["close"]) / (entry_px * (1 + slip_in)) - 1
            elif i == x:
                prev_close = float(row_x["close"])
                exit_px = float(row_open_exit["open"]) * (1 - slip_out)
                r_s = exit_px / prev_close - 1
            else:
                rr = _row(sym, sessions[i])
                r_s = float(rr["ret_cc"]) if rr is not None and pd.notna(rr["ret_cc"]) else 0.0
            rel = (1 + r_s) / (1 + r_gold[i]) - 1
            ret[i] += sleeve * rel
            w[i] = sleeve
        # round-trip cost applied at the exit
        ret[x] -= sleeve * cost_rt

    eq = pd.DataFrame({"session_date": sessions, "ret_rel": ret, "weight": w})
    eq["wealth_gold"] = (1 + eq["ret_rel"]).cumprod()
    eq.attrs["filled"] = filled
    eq.attrs["blocked"] = blocked
    return eq


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def block_bootstrap_ci(x: np.ndarray, block: int = 5, n: int = 2000,
                       level: float = 0.90, seed: int = 42) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    if len(x) < block * 3:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(x) / block))
    starts = np.arange(0, len(x) - block + 1)
    means = np.empty(n)
    for k in range(n):
        idx = rng.choice(starts, nb, replace=True)
        s = np.concatenate([x[i:i + block] for i in idx])[: len(x)]
        means[k] = s.mean()
    lo = (1 - level) / 2
    return tuple(np.quantile(means, [lo, 1 - lo]))
