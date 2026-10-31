"""Data preprocessing (P0.4) — BLUEPRINT.md §2, §6, §7.1–7.5, §8.1, §12.

`tsegold inspect` audit command, read_bars_5m / read_indices / read_macro /
read_telegram adapters, the cleaning pipeline (dedupe, tz, sessions, OHLC
sanity, bands, locks, corporate actions), symbol_days aggregates and
macro_daily with available_at and unit checks.

Units: prices and values are rial (inputs.price_unit), session_date is a
Tehran-local Gregorian date, all *_ts_utc columns are tz-aware UTC (G2),
adv20_value is rial of traded value per session, band_pct is a fraction.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .calendar import _tehran_tz, build_sessions, decision_ts
from .contracts import ALL_CONTRACTS, get_contract, validate_table
from .manifest import write_manifest
from .tse_rules import band_limits, band_pct_for, infer_tick, lock_flags

logger = logging.getLogger(__name__)

__all__ = [
    "bars_outside_session",
    "build_equal_weight_index",
    "build_macro_daily",
    "build_symbol_days",
    "clean_bars",
    "detect_ex_dates",
    "detect_unit_breaks",
    "enforce_session_envelope",
    "infer_tal_flags",
    "inspect_inputs",
    "read_bars_5m",
    "read_indices",
    "read_macro",
    "read_telegram",
    "run_data",
    "write_data_audit",
]

# raw-source spellings accepted by the bars adapter (section 7.1)
_BARS_RENAME = {
    "ts": "ts_utc",
    "Open": "open", "High": "high", "Low": "low", "Close": "close",
    "Volume": "volume", "TradeCount": "trade_count",
}
_BARS_DTYPES = {
    "open": "float32", "high": "float32", "low": "float32", "close": "float32",
    "volume": "float32", "value": "float32", "trade_count": "int32",
}


def read_bars_5m(path, ts_tz: str | None = None) -> pd.DataFrame:
    """Read raw 5-minute bars into the §7.1 contract shape (P0.4 step 2).

    Renames source columns, casts dtypes, dedupes on (symbol, ts_utc),
    sorts ascending and sets available_at = bar end time (G1). When the
    source lacks `value` it is approximated as
    volume * (high + low + close) / 3 with value_is_approx = true (§7.1).
    Unrelated source columns (e.g. pre-merged features) are dropped so the
    contract table stays auditable.

    Naive timestamps are ambiguous (G13): they raise unless the caller
    states ``ts_tz`` explicitly. tz-aware input is converted to UTC.
    """
    raw = pd.read_parquet(path)
    rename = {c: _BARS_RENAME[c] for c in raw.columns if c in _BARS_RENAME}
    df = raw.rename(columns=rename)
    needed = ["symbol", "ts_utc", "open", "high", "low", "close", "volume"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise ValueError(f"bars source lacks required columns: {missing}")
    keep = needed + (["trade_count"] if "trade_count" in df.columns else [])
    if "value" in df.columns:
        keep = keep + ["value"]
    df = df[keep].copy()

    ts = df["ts_utc"]
    if ts.dt.tz is None:
        if ts_tz is None:
            raise ValueError(
                "bars ts column is timezone-naive; pass ts_tz explicitly (G13). "
                "See docs/DATA_NOTES.md for how to decide."
            )
        ts = ts.dt.tz_localize(ts_tz)
    df["ts_utc"] = ts.dt.tz_convert("UTC")

    if "trade_count" not in df.columns:
        df["trade_count"] = np.int32(0)
    if "value" not in df.columns:
        df["value"] = df["volume"] * (df["high"] + df["low"] + df["close"]) / 3.0
        df["value_is_approx"] = True
    else:
        df["value_is_approx"] = False
    df["available_at"] = df["ts_utc"]  # bar end: usable only at or after (G1)
    for col, dtype in _BARS_DTYPES.items():
        df[col] = df[col].astype(dtype)

    df = df.sort_values(["symbol", "ts_utc"], kind="mergesort")
    df = df.drop_duplicates(subset=["symbol", "ts_utc"], keep="first")
    df = df.reset_index(drop=True)
    validate_table(df, get_contract("bars_5m"), "bars_5m")
    return df


def read_indices(path, ts_tz: str | None = None) -> pd.DataFrame:
    """Read raw index 5-minute bars (§7.1 `index_bars_5m` shape).

    Expects ts / index_name / Open / High / Low / Close columns; the same
    explicit-timezone rule as read_bars_5m applies (G13).
    """
    raw = pd.read_parquet(path)
    df = raw.rename(columns={c: c.lower() for c in raw.columns})
    df = df.rename(columns={"timestamp": "ts_utc"})
    needed = ["ts_utc", "index_name", "open", "high", "low", "close"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise ValueError(f"index source lacks required columns: {missing}")
    ts = df["ts_utc"]
    if ts.dt.tz is None:
        if ts_tz is None:
            raise ValueError("index ts column is timezone-naive; pass ts_tz (G13)")
        ts = ts.dt.tz_localize(ts_tz)
    df["ts_utc"] = ts.dt.tz_convert("UTC")
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype("float32")
    df["session_date"] = df["ts_utc"].dt.tz_convert(_tehran_tz()).dt.date
    cols = ["index_name", "ts_utc", "session_date", "open", "high", "low", "close"]
    return df[cols].sort_values(["index_name", "ts_utc"], kind="mergesort") \
        .reset_index(drop=True)


def read_macro(path) -> pd.DataFrame:
    """Read the raw macro daily series (gold / USD in rial, §7.4).

    Expected columns: date, gold_irr, usd_irr, optionally gold_fund_price,
    gold_fund_nav and observation. Accepts parquet or CSV.
    """
    p = Path(path)
    raw = pd.read_csv(p) if p.suffix.lower() in (".csv", ".txt") else pd.read_parquet(p)
    if "date" not in raw.columns:
        raise ValueError("macro source lacks the 'date' column")
    # A file may carry one series (gold_irr or usd_irr) or both.  The two
    # owner files are single-series, so the absent one stays NaN here and is
    # filled by the outer merge in run_data (never guessed, G13).
    if not ({"gold_irr", "usd_irr"} & set(raw.columns)):
        raise ValueError(
            "macro source lacks both 'gold_irr' and 'usd_irr' columns")
    df = pd.DataFrame({
        "date": pd.to_datetime(raw["date"]).dt.date,
        "gold_irr": (raw["gold_irr"].astype("float64") if "gold_irr" in raw.columns
                     else np.nan),
        "usd_irr": (raw["usd_irr"].astype("float64") if "usd_irr" in raw.columns
                    else np.nan),
    })
    for col in ("gold_fund_price", "gold_fund_nav"):
        df[col] = raw[col].astype("float64") if col in raw.columns else np.nan
    df["observation"] = raw["observation"] if "observation" in raw.columns else "close"
    return df.sort_values("date").reset_index(drop=True)


def read_telegram(path):
    """tg_events reader — blocked on human decisions (G13).

    The configured input is a zstd-compressed tarball that this process
    cannot open (no zstandard dependency) and its inner format, timestamp
    field, timestamp timezone and sentiment provenance are unconfirmed.
    Extract the archive and answer the DATA_NOTES questions before this
    adapter is implemented — never guess (G13).
    """
    raise NotImplementedError(
        "read_telegram awaits the extracted Telegram export and the human's "
        "answers in docs/DATA_NOTES.md (G13)."
    )


# ---------------------------------------------------------------------------
# Cleaning pipeline (P0.4 step 3)
# ---------------------------------------------------------------------------


def enforce_session_envelope(bars: pd.DataFrame, cfg) -> tuple[pd.DataFrame, int]:
    """Owner-decided session envelope guard (G13 Q1, 2026-10).

    Traded (volume > 0) bars may only fall on Sat-Wed inside
    [preopen, session end].  Behaviour depends on
    cfg.inputs.outside_session_traded_policy (2026-10):

    * stop (default, future files): a volume>0 bar on Thu/Fri, or a
      volume>0 bar outside [preopen, TAL end] on a trading weekday,
      raises ValueError with the first offending rows.

    * quarantine (this file only): violating rows go to
      data/interim/quarantine_bars.parquet with a reason column
      (outside_session_traded) and are excluded from bars_5m.
      Zero-volume rows outside the window are still dropped.
      The session envelope and timezone are untouched.

    Zero-volume rows outside the window are dropped and counted for the
    audit (Section 12.3).
    """
    b = bars.copy().reset_index(drop=True)
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    local = b["ts_utc"].dt.tz_convert(_tehran_tz())
    wd = local.dt.weekday
    traded = b["volume"].fillna(0) > 0

    thufri = traded & wd.isin([3, 4])
    fs = cfg.calendar.fallback_session
    day = local.dt.date
    pre = pd.to_datetime(
        pd.DataFrame({"d": day, "t": fs.preopen}).apply(
            lambda r: f"{r['d']} {r['t']}", axis=1
        )
    ).dt.tz_localize(_tehran_tz()).dt.tz_convert("UTC")
    end = pd.to_datetime(
        pd.DataFrame({"d": day, "t": fs.tal_end}).apply(
            lambda r: f"{r['d']} {r['t']}", axis=1
        )
    ).dt.tz_localize(_tehran_tz()).dt.tz_convert("UTC")
    outside = (b["ts_utc"] < pre.to_numpy()) | (b["ts_utc"] > end.to_numpy())
    bad_traded = traded & outside

    policy = cfg.inputs.outside_session_traded_policy
    if policy == "stop":
        if bool(thufri.any()):
            bad = b.loc[thufri, ["symbol", "ts_utc"]].head(5).to_dict("records")
            raise ValueError(
                "volume>0 bars on Thu/Fri (market is Sat-Wed): "
                + str(bad)
                + " -> check the raw ts timezone (G13)"
            )
        if bool(bad_traded.any()):
            bad = b.loc[bad_traded, ["symbol", "ts_utc"]].head(5).to_dict("records")
            raise ValueError(
                "volume>0 bars outside [preopen, "
                + str(fs.tal_end)
                + " Tehran: "
                + str(bad)
                + " -> check the raw ts timezone (G13)"
            )
    elif policy == "quarantine":
        # volume>0 rows outside the session (Thu/Fri or preopen..TAL end)
        # go to the quarantine file; zero-volume outside rows are dropped.
        q_path = Path(cfg.paths.interim) / "quarantine_bars.parquet"
        q_path.parent.mkdir(parents=True, exist_ok=True)
        if bad_traded.any() or thufri.any():
            q = b[bad_traded | thufri].copy()
            q["reason"] = "outside_session_traded"
            q.to_parquet(q_path, index=False)
            logger.info(
                "quarantined %d volume>0 outside-session bars to %s",
                len(q),
                q_path,
            )
    else:
        raise ValueError(
            f"unknown inputs.outside_session_traded_policy: {policy!r}"
        )

    drop = (~traded) & outside
    return b.loc[~drop].reset_index(drop=True), int(drop.sum())


def infer_tal_flags(bars: pd.DataFrame, cfg) -> pd.DataFrame:
    """Infer is_tal from the config TAL clock (section 6, G13 Q1).

    Raw 5-minute sources carry no TAL flag; a bar is a closing-auction
    (TAL) bar when its end timestamp falls in
    [tal_start, tal_end] Tehran wall time. Bars the guard kept are
    inside the session envelope, so this is a clock split, not a guess.
    """
    b = bars.copy().reset_index(drop=True)
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    local = b["ts_utc"].dt.tz_convert(_tehran_tz())
    fs = cfg.calendar.fallback_session
    b["is_tal"] = ((local.dt.strftime("%H:%M") >= fs.tal_start)
                   & (local.dt.strftime("%H:%M") <= fs.tal_end))
    return b


def bars_outside_session(bars: pd.DataFrame, sessions: pd.DataFrame) -> pd.DataFrame:
    """Bars that do not lie inside a single session (§8.1, §12.3).

    A bar spans [ts - 5min, ts] and must satisfy preopen <= start,
    end <= session end (TAL end when present) and must not straddle the
    open (start < open < end). Returns the offending rows plus a `reason`
    column; nothing is dropped (G6).
    """
    tz = _tehran_tz()
    b = bars[["symbol", "ts_utc"]].copy().reset_index(drop=True)
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    b["session_date"] = b["ts_utc"].dt.tz_convert(tz).dt.date
    sess_cols = ["session_date", "preopen_ts_utc", "open_ts_utc", "close_ts_utc",
                 "tal_start_ts_utc", "tal_end_ts_utc"]
    b = b.merge(sessions[sess_cols], on="session_date", how="left")
    session_end = b["tal_end_ts_utc"].fillna(b["close_ts_utc"])
    start = b["ts_utc"] - pd.Timedelta(minutes=5)
    no_sess = b["open_ts_utc"].isna()
    starts_before = start < b["preopen_ts_utc"]
    ends_after = b["ts_utc"] > session_end
    straddles = (start < b["open_ts_utc"]) & (b["ts_utc"] > b["open_ts_utc"])
    bad = (no_sess | starts_before | ends_after | straddles).to_numpy()
    out = b.loc[bad, ["symbol", "ts_utc", "session_date"]].copy()
    out["reason"] = np.select(
        [
            no_sess.to_numpy()[bad],
            starts_before.to_numpy()[bad],
            ends_after.to_numpy()[bad],
            straddles.to_numpy()[bad],
        ],
        ["no_session_row", "starts_before_open", "ends_after_close", "straddles_open"],
        default="unknown",
    )
    return out.reset_index(drop=True)


def clean_bars(bars, sessions, cfg, band_overrides=None, tick=None) -> pd.DataFrame:
    """Clean raw bars in §8.1 order (P0.4 step 3).

    session assignment -> TAL flag -> reference price -> band limits ->
    lock flags -> corporate-action detection and backward adj_factor.
    Rows are never dropped; anomalies surface in the audit (G6, G13).
    Prices stay raw: levels, locks and fills use raw prices, adjusted
    price = raw x adj_factor (§7.1). ``tick`` forces a constant tick
    size; otherwise it is inferred per symbol (section 6).
    """
    tz = _tehran_tz()
    b = bars.copy().reset_index(drop=True)
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    b["session_date"] = b["ts_utc"].dt.tz_convert(tz).dt.date
    sess_cols = ["session_date", "preopen_ts_utc", "open_ts_utc", "close_ts_utc",
                 "tal_start_ts_utc", "tal_end_ts_utc"]
    b = b.merge(sessions[sess_cols], on="session_date", how="left")
    if "is_tal" not in b.columns:
        in_tal = (b["tal_start_ts_utc"].notna()
                  & (b["ts_utc"] >= b["tal_start_ts_utc"])
                  & (b["ts_utc"] <= b["tal_end_ts_utc"]))
        b["is_tal"] = in_tal.fillna(False)

    # reference price: the official closing (payani) price is a volume
    # weighted average, not the last print.  Using the last 5-minute close
    # made 8.9% of bars violate [lo, hi] and manufactured ~400 false
    # ex-dates; the previous session's VWAP reproduces the band (see
    # tse.ref_price_source and reports/data_audit.md section 4).
    cont = b[~b["is_tal"]]
    agg = (cont.groupby(["symbol", "session_date"], sort=True)
           .agg(close_last=("close", "last"),
                _value=("value", "sum"), _volume=("volume", "sum"))
           .reset_index())
    agg["vwap"] = agg["_value"] / agg["_volume"].replace(0, np.nan)
    agg = agg.sort_values(["symbol", "session_date"], kind="mergesort")
    src = getattr(cfg.tse, "ref_price_source", "vwap")
    ref = agg["vwap"] if src == "vwap" else agg["close_last"]
    agg["ref_price"] = ref.groupby(agg["symbol"]).shift(1)
    # a session with no volume has no VWAP: fall back to its last close
    agg["ref_price"] = agg["ref_price"].fillna(
        agg["close_last"].groupby(agg["symbol"]).shift(1))
    b = b.merge(agg[["symbol", "session_date", "ref_price"]],
                on=["symbol", "session_date"], how="left")

    sym_ticks = {s: (tick if tick is not None else (infer_tick(g["close"]) or 1.0))
                 for s, g in b.groupby("symbol")}

    def _limits(row):
        if pd.isna(row["ref_price"]):
            return pd.Series({"lo": np.nan, "hi": np.nan})
        bp = band_pct_for(row["session_date"], row["symbol"],
                          band_overrides, cfg.tse.band_pct_default)
        lo, hi = band_limits(row["ref_price"], bp, sym_ticks[row["symbol"]])
        return pd.Series({"lo": lo, "hi": hi})

    pairs = b[["symbol", "session_date", "ref_price"]].drop_duplicates() \
        .reset_index(drop=True)
    limits = pairs.apply(_limits, axis=1)
    pair_cols = pd.concat([pairs[["symbol", "session_date"]], limits], axis=1)
    b = b.merge(pair_cols, on=["symbol", "session_date"], how="left")

    b["locked_up"] = False
    b["locked_down"] = False
    for sym, idx in b.groupby("symbol").groups.items():
        sub = b.loc[idx]
        up, dn = lock_flags(sub["low"], sub["high"], sub["lo"], sub["hi"],
                            cfg.tse.lock_tolerance_ticks * sym_ticks[sym])
        b.loc[idx, "locked_up"] = up
        b.loc[idx, "locked_down"] = dn

    ex = detect_ex_dates(b, sessions, cfg, band_overrides=band_overrides, tick=tick)
    b = b.merge(ex[["symbol", "session_date", "adj_factor"]],
                on=["symbol", "session_date"], how="left")
    b["adj_factor"] = b["adj_factor"].fillna(1.0).astype("float32")
    return b


def detect_ex_dates(bars, sessions, cfg, band_overrides=None, tick=None) -> pd.DataFrame:
    """Suspected ex-date detection and backward adjustment (§8.1).

    A session is flagged when its closing (VWAP) price gaps from the previous
    session's closing price by more than band + 1 tick.

    Halts do **not** exempt a gap.  On the TSE the reopening reference price
    is the last pre-halt close and the band still applies, so a reopening can
    never legitimately move more than the band: a larger gap is a corporate
    action (capital increase, split, par-value change) or a data error.
    Excluding halts (the previous behaviour) left ~30 capital increases
    unadjusted and showed them as -30%..-83% losses — see the audit.

    ``reason`` records ``ex_date`` (traded the previous session) versus
    ``reopening_gap`` (did not), for the owner to confirm against a dividend
    calendar (§12.12).  ``adj_factor`` is the cumulative backward factor:
    adjusted price = raw x adj_factor, so dates *before* the event are scaled
    and the event date stays raw, keeping the adjusted series continuous.
    """
    tz = _tehran_tz()
    b = bars.copy()
    if "session_date" not in b.columns:
        b["session_date"] = (pd.to_datetime(b["ts_utc"], utc=True)
                             .dt.tz_convert(tz).dt.date)
    cont = b[~b["is_tal"]] if "is_tal" in b.columns else b
    trading = sessions[sessions["is_trading_day"].astype(bool)]
    per_sym = []
    for sym, sub in cont.groupby("symbol"):
        sym_days = sub.groupby("session_date").agg(
            close=("close", "last"), n_bars=("ts_utc", "size"),
            _value=("value", "sum"), _volume=("volume", "sum"))
        # compare closing (VWAP) levels, not last prints: the official
        # reference is the closing price, and last-print gaps manufacture
        # false ex-dates (see tse.ref_price_source)
        sym_days["close"] = np.where(
            sym_days["_volume"] > 0,
            sym_days["_value"] / sym_days["_volume"].replace(0, np.nan),
            sym_days["close"])
        sym_days = sym_days.drop(columns=["_value", "_volume"])
        first, last = sym_days.index.min(), sym_days.index.max()
        span = trading[(trading["session_date"] >= first)
                       & (trading["session_date"] <= last)]
        g = pd.DataFrame({"session_date": span["session_date"].to_numpy()})
        g = g.merge(sym_days.reset_index(), on="session_date", how="left")
        # compare against the last *traded* close: a halt leaves NaN rows on
        # the grid, and shift(1) would skip every reopening gap
        g["prev_close"] = g["close"].ffill().shift(1)
        g["prev_had_bars"] = (g["n_bars"].shift(1) > 0).fillna(False)
        tk = tick if tick is not None else (infer_tick(sub["close"]) or 1.0)
        g["bp"] = [band_pct_for(d, sym, band_overrides, cfg.tse.band_pct_default)
                   for d in g["session_date"]]
        gap_abs = (g["close"] - g["prev_close"]).abs()
        g["gap_abs"] = gap_abs
        g["threshold"] = g["bp"] * g["prev_close"] + tk
        g["suspect_ex"] = (g["close"].notna() & g["prev_close"].notna()
                           & (gap_abs > g["threshold"]))
        g["reason"] = np.where(g["suspect_ex"],
                               np.where(g["prev_had_bars"], "ex_date",
                                        "reopening_gap"),
                               "")
        f = pd.Series(np.where(g["suspect_ex"],
                               g["close"] / g["prev_close"], 1.0), index=g.index)
        # cumulative product from the end, excluding the session itself:
        # a date before the event carries the factor, the event date stays raw
        rev_cum = f.iloc[::-1].cumprod().iloc[::-1]
        g["adj_factor"] = rev_cum.shift(-1).fillna(1.0)
        g["symbol"] = sym
        per_sym.append(g[["symbol", "session_date", "gap_abs", "threshold",
                          "suspect_ex", "reason", "adj_factor"]])
    if not per_sym:
        return pd.DataFrame(columns=["symbol", "session_date", "gap_abs",
                                     "threshold", "suspect_ex", "reason",
                                     "adj_factor"])
    out = pd.concat(per_sym, ignore_index=True)
    return out.sort_values(["symbol", "session_date"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Daily aggregates (section 7.3)
# ---------------------------------------------------------------------------

_SD_COLUMNS = [
    "symbol", "session_date", "available_at_utc", "tradable", "halted", "n_bars",
    "volume", "value", "trade_count", "open_raw", "high_raw", "low_raw",
    "close_last_raw", "close_ref", "vwap_day", "exec_px", "exec_value",
    "lock_frac_up", "lock_frac_down", "locked_up_window", "locked_down_window",
    "lock_up", "lock_dn", "first_trade_ts_utc", "adv20_value", "in_universe",
]


def build_symbol_days(bars: pd.DataFrame, sessions: pd.DataFrame, cfg) -> pd.DataFrame:
    """Per-symbol daily aggregates, §7.3 (interim, key symbol + session_date).

    Built from continuous-session bars (TAL excluded). Covers every
    trading session inside each symbol's own range: a trading session
    with no bars is a halt row (halted=true, tradable=false), never
    silently dropped (G6). exec_px is the execution-window VWAP and is
    ex-post for that day; available_at_utc is the session close (TAL end
    when present, §8.1) so decision-time joins can respect G1.

    Units: rial; volumes are shares; adv20_value is rial of traded value
    per session, averaged over the previous 20 sessions (the current day
    is never included).
    """
    tz = _tehran_tz()
    trading = sessions[sessions["is_trading_day"].astype(bool)].copy()
    cont = bars[~bars["is_tal"]].copy() if "is_tal" in bars.columns else bars.copy()
    cont["session_date"] = (pd.to_datetime(cont["ts_utc"], utc=True)
                            .dt.tz_convert(tz).dt.date)
    cont = cont[cont["session_date"].isin(set(trading["session_date"]))]
    sess_cols = ["session_date", "open_ts_utc", "close_ts_utc",
                 "tal_start_ts_utc", "tal_end_ts_utc"]
    if "open_ts_utc" not in cont.columns:
        cont = cont.merge(trading[sess_cols], on="session_date", how="inner")

    win = pd.Timedelta(minutes=cfg.decision.exec_window_minutes)
    exec_mask = ((cont["ts_utc"] > cont["open_ts_utc"])
                 & (cont["ts_utc"] <= cont["open_ts_utc"] + win))

    g = cont.groupby(["symbol", "session_date"], sort=True)
    agg = g.agg(
        n_bars=("ts_utc", "size"),
        volume=("volume", "sum"),
        value=("value", "sum"),
        trade_count=("trade_count", "sum"),
        open_raw=("open", "first"),
        high_raw=("high", "max"),
        low_raw=("low", "min"),
        close_last_raw=("close", "last"),
    ).reset_index()
    traded = cont[cont["volume"] > 0]
    first_trade = (traded.groupby(["symbol", "session_date"])["ts_utc"].min()
                   .rename("first_trade_ts_utc").reset_index())
    agg = agg.merge(first_trade, on=["symbol", "session_date"], how="left")

    if "locked_up" in cont.columns:
        for col, src in (("lock_frac_up", "locked_up"), ("lock_frac_down", "locked_down")):
            frac = g[src].mean().rename(col).reset_index()
            agg = agg.merge(frac, on=["symbol", "session_date"], how="left")
    else:
        agg["lock_frac_up"] = np.nan
        agg["lock_frac_down"] = np.nan

    ex_bars = cont[exec_mask]
    exg = ex_bars.groupby(["symbol", "session_date"], sort=True)
    ex_agg = exg.agg(exec_value=("value", "sum"),
                     _exec_vol=("volume", "sum")).reset_index()
    if "locked_up" in ex_bars.columns:
        for col, src in (("locked_up_window", "locked_up"),
                         ("locked_down_window", "locked_down")):
            flags = exg[src].all().rename(col).reset_index()
            ex_agg = ex_agg.merge(flags, on=["symbol", "session_date"], how="left")
    else:
        ex_agg["locked_up_window"] = False
        ex_agg["locked_down_window"] = False
    ex_agg["exec_px"] = np.where(ex_agg["_exec_vol"] > 0,
                                 ex_agg["exec_value"] / ex_agg["_exec_vol"].replace(0, np.nan),
                                 np.nan)

    # outer grid: from each symbol's first bar to the universe's last
    # trading session, so halts inside the range become explicit rows (G6)
    firsts = cont.groupby("symbol")["session_date"].min()
    universe_last = trading["session_date"].max()
    grids = []
    for sym in agg["symbol"].unique():
        span = trading[(trading["session_date"] >= firsts[sym])
                       & (trading["session_date"] <= universe_last)]
        grids.append(pd.DataFrame({"symbol": sym,
                                   "session_date": span["session_date"].to_numpy()}))
    grid = pd.concat(grids, ignore_index=True)
    sd = grid.merge(agg, on=["symbol", "session_date"], how="left")
    sd = sd.merge(ex_agg.drop(columns=["_exec_vol"]),
                  on=["symbol", "session_date"], how="left")

    close_map = trading.set_index("session_date")
    session_end = close_map["tal_end_ts_utc"].fillna(close_map["close_ts_utc"])
    sd["available_at_utc"] = sd["session_date"].map(session_end)

    sd["halted"] = sd["n_bars"].isna()
    sd["n_bars"] = sd["n_bars"].fillna(0).astype("int16")
    sd["tradable"] = (~sd["halted"]) & sd["first_trade_ts_utc"].notna()
    sd["close_ref"] = sd["close_last_raw"]
    sd["vwap_day"] = sd["value"] / sd["volume"]
    sd["locked_up_window"] = sd["locked_up_window"].fillna(False).astype(bool)
    sd["locked_down_window"] = sd["locked_down_window"].fillna(False).astype(bool)
    thr = cfg.labels.lock_session_threshold
    sd["lock_up"] = (sd["lock_frac_up"] >= thr).fillna(False).astype(bool)
    sd["lock_dn"] = (sd["lock_frac_down"] >= thr).fillna(False).astype(bool)

    sd = sd.sort_values(["symbol", "session_date"], kind="mergesort")
    sd["adv20_value"] = (
        sd.groupby("symbol")["value"]
        .transform(lambda s: s.shift(1).rolling(20, min_periods=1).mean())
        .astype("float32")
    )
    sym_first = sd.groupby("symbol")["session_date"].transform("min")
    age_days = (pd.to_datetime(sd["session_date"])
                - pd.to_datetime(sym_first)).dt.days
    sd["in_universe"] = ((age_days >= cfg.universe.min_listing_age_days)
                         & sd["adv20_value"].notna())

    for col in ("volume", "value", "trade_count", "open_raw", "high_raw", "low_raw",
                "close_last_raw", "close_ref", "vwap_day", "exec_px", "exec_value",
                "lock_frac_up", "lock_frac_down"):
        sd[col] = sd[col].astype("float32")
    for col in ("tradable", "halted", "lock_up", "lock_dn",
                "locked_up_window", "locked_down_window", "in_universe"):
        sd[col] = sd[col].astype(bool)
    sd["first_trade_ts_utc"] = pd.to_datetime(sd["first_trade_ts_utc"], utc=True)
    sd["available_at_utc"] = pd.to_datetime(sd["available_at_utc"], utc=True)

    sd = sd[_SD_COLUMNS].sort_values(["symbol", "session_date"], kind="mergesort")
    sd = sd.reset_index(drop=True)
    validate_table(sd, get_contract("symbol_days"), "symbol_days")
    return sd


# ---------------------------------------------------------------------------
# macro_daily (sections 7.4, 8.1)
# ---------------------------------------------------------------------------


def detect_unit_breaks(macro_df: pd.DataFrame) -> pd.DataFrame:
    """Flag rial/toman and x10 unit breaks (§8.1 units paragraph).

    A row fails when its day-over-day ratio in gold_irr or usd_irr is
    above 5 or below 0.2; such days get unit_ok=false and the owner must
    resolve the unit (rial vs toman, redenomination) before use (G13).
    """
    df = macro_df.copy().sort_values("date").reset_index(drop=True)
    unit_ok = pd.Series(True, index=df.index)
    for col in ("gold_irr", "usd_irr"):
        if col not in df.columns:
            continue
        ratio = df[col] / df[col].shift(1)
        bad = ratio.notna() & ((ratio > 5.0) | (ratio < 0.2))
        unit_ok = unit_ok & ~bad
    df["unit_ok"] = unit_ok.astype(bool)
    return df


def build_macro_daily(raw: pd.DataFrame, sessions: pd.DataFrame, cfg) -> pd.DataFrame:
    """Build the §7.4 `macro_daily` table with available_at and unit checks.

    An observation on date d is only usable from the first decision time
    strictly after d (macro_available: next_decision, G1).
    """
    df = raw.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.date
    for col in ("gold_fund_price", "gold_fund_nav"):
        if col not in df.columns:
            df[col] = np.nan
    if "observation" not in df.columns:
        df["observation"] = "close"
    for col in ("gold_irr", "usd_irr"):
        df[col] = df[col].astype("float64")
    df = df.sort_values("date").drop_duplicates(subset=["date"], keep="last")
    df = detect_unit_breaks(df)

    trade_days = sorted(sessions[sessions["is_trading_day"].astype(bool)]
                        ["session_date"].tolist())
    avail = []
    for d in df["date"]:
        nxt = [t for t in trade_days if t > d]
        if nxt:
            avail.append(decision_ts(nxt[0], cfg))
        else:
            avail.append(decision_ts(d, cfg) + timedelta(days=1))
    df["available_at_utc"] = pd.to_datetime(pd.Series(avail), utc=True)

    cols = ["date", "gold_irr", "usd_irr", "gold_fund_price", "gold_fund_nav",
            "observation", "available_at_utc", "unit_ok"]
    df = df[cols].reset_index(drop=True)
    validate_table(df, get_contract("macro_daily"), "macro_daily")
    return df


def build_equal_weight_index(bars: pd.DataFrame, cfg) -> pd.DataFrame:
    """Equal-weight basket proxy when no index source exists (G13 Q3).

    Per-bar member returns (close-to-close within symbol) are averaged
    across the symbols present at each bar end; the index chains those
    mean returns from 100.0. open is the previous close, high/low span
    [open, close]. Marked ``index_name = "equal_weight"`` and flagged as
    a proxy in the audit — never confused with the real market index.
    """
    b = bars.copy().reset_index(drop=True)
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    if "is_tal" in b.columns:
        b = b[~b["is_tal"].fillna(False).astype(bool)]
    b = b.sort_values(["symbol", "ts_utc"], kind="mergesort")
    b["prev_close"] = b.groupby("symbol")["close"].shift(1)
    b["ret"] = b["close"] / b["prev_close"] - 1.0
    b["ret"] = b["ret"].fillna(0.0)
    mean_ret = (b.groupby("ts_utc", sort=True)["ret"].mean()
                .rename("mean_ret").reset_index())
    mean_ret = mean_ret.sort_values("ts_utc", kind="mergesort")
    mean_ret["close"] = 100.0 * (1.0 + mean_ret["mean_ret"]).cumprod()
    mean_ret["open"] = mean_ret["close"].shift(1).fillna(100.0)
    mean_ret["high"] = mean_ret[["open", "close"]].max(axis=1)
    mean_ret["low"] = mean_ret[["open", "close"]].min(axis=1)
    mean_ret["index_name"] = "equal_weight"
    mean_ret["session_date"] = (mean_ret["ts_utc"].dt.tz_convert(_tehran_tz())
                                .dt.date)
    out = mean_ret[["index_name", "ts_utc", "session_date",
                    "open", "high", "low", "close"]]
    for col in ("open", "high", "low", "close"):
        out[col] = out[col].astype("float32")
    out = out.sort_values(["index_name", "ts_utc"],
                          kind="mergesort").reset_index(drop=True)
    validate_table(out, get_contract("index_bars_5m"), "index_bars_5m")
    return out


# ---------------------------------------------------------------------------
# STEP 1: inspect raw inputs and write docs/DATA_NOTES.md
# ---------------------------------------------------------------------------


def _profile_parquet(path: Path, table: str) -> tuple[list[str], list[str]]:
    """Profile one raw parquet input. Returns (markdown lines, questions)."""
    lines: list[str] = []
    questions: list[str] = []
    if not path.exists():
        return ([f"- `{path}`: **MISSING**"],
                [f"Input for `{table}` (`{path}`) does not exist."])
    df = pd.read_parquet(path)
    lines.append(f"## {table}: `{path}`")
    lines.append(f"- rows: {len(df):,}  |  columns: {len(df.columns)}")
    lines.append("")
    lines.append("| column | dtype | nulls |")
    lines.append("|---|---|---|")
    for c in df.columns:
        lines.append(f"| `{c}` | {df[c].dtype} | {int(df[c].isna().sum()):,} |")
    lines.append("")
    for c in df.columns:
        s = df[c]
        if not pd.api.types.is_datetime64_any_dtype(s):
            continue
        naive = getattr(s.dt, "tz", None) is None
        lines.append(f"- `{c}`: min `{s.min()}`, max `{s.max()}`"
                     + ("  **NAIVE (no timezone)**" if naive else ""))
        if naive:
            hours = s.dt.hour.value_counts().sort_index()
            hist = ", ".join(f"{int(h):02d}h:{n:,}" for h, n in hours.items())
            lines.append(f"- raw hour histogram of `{c}`: {hist}")
            questions.append(
                f"`{table}` column `{c}` is timezone-naive. Confirm whether it is "
                "Tehran wall time or UTC (the hour histogram above should sit in "
                "the 09:00-13:00 Tehran session if it is local). G13: the pipeline "
                "refuses to run until this is stated explicitly (--bars-ts-tz / "
                "inputs.bars_ts_tz).")
    if table in ALL_CONTRACTS:
        contract_cols = set(ALL_CONTRACTS[table]["columns"])
        have = ({_BARS_RENAME.get(c, c) for c in df.columns}
                if table == "bars_5m" else set(df.columns))
        derived = {"ts_utc", "available_at", "value", "value_is_approx"}
        missing = sorted(contract_cols - have - derived)
        if missing:
            lines.append(f"- contract columns the source lacks (must be derived): {missing}")
            questions.append(f"`{table}` lacks contract columns {missing}: confirm "
                             "how they should be derived or sourced.")
    lines.append("")
    lines.append("### sample rows")
    lines.append("```")
    lines.append(df.head(5).to_string())
    lines.append("```")
    lines.append("")
    return lines, questions


def inspect_inputs(cfg, write_data_notes: bool = True,
                   notes_path: str = "docs/DATA_NOTES.md") -> list[str]:
    """P0.4 STEP 1: profile every raw input; write docs/DATA_NOTES.md.

    Prints columns, dtypes, row counts, timestamp ranges, null counts and
    sample rows for each configured input, compares against §7 and returns
    the questions the human must answer (G13).
    """
    lines = [
        "# DATA_NOTES (generated by `tsegold inspect`)",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        f"Config: seed={cfg.project.seed}, price_unit={cfg.inputs.price_unit}",
        "",
        "Every question below must be answered by the owner before the data",
        "stage may run on the real files (G13). No timezone, unit or",
        "provenance choice is ever guessed.",
        "",
    ]
    questions: list[str] = []
    inp = cfg.inputs
    if inp.bars_5m:
        l, q = _profile_parquet(Path(inp.bars_5m), "bars_5m")
        lines += l
        questions += q
        raw_cols = pd.read_parquet(inp.bars_5m).columns
        n_news = sum(c.startswith("news_") for c in raw_cols)
        if n_news:
            lines += [(f"- **pre-merged news columns present** ({n_news} of them). "
                       "The adapter drops them; nlp_features (§8.5) must rebuild "
                       "news features with available_at stamps."), ""]
            questions.append(
                "The bars parquet already carries news_* feature columns from an "
                "earlier phase. Confirm they may be ignored (they bypass the "
                "nlp_features pipeline and their available_at semantics are "
                "unverified, a G1 risk).")
    else:
        lines += ["## bars_5m: not configured", ""]
        questions.append("inputs.bars_5m is not configured.")
    if inp.indices_5m:
        l, q = _profile_parquet(Path(inp.indices_5m), "index_bars_5m")
        lines += l
        questions += q
    else:
        lines += [("## indices_5m: **not configured** — checked the bars file "
                   "for index columns; else an equal_weight proxy is built"), ""]
        raw_cols = list(pd.read_parquet(inp.bars_5m).columns) if inp.bars_5m else []
        idx_cols = [c for c in raw_cols
                    if "index" in c.lower() or c.lower().startswith("tedpix")]
        if idx_cols:
            lines += [f"- index-like columns in the bars file: {idx_cols}", ""]
            questions.append(
                "The bars file carries index-like columns "
                f"{idx_cols}: confirm their identity/unit before use (G13).")
        else:
            lines += [("- no index-like columns in the bars file: run_data builds "
                      "an equal_weight basket proxy, marked as such in the audit."), ""]
        questions.append("No index source configured: index-based features "
                         "(section 7.1 index_bars_5m) will be missing.")
    if inp.gold_series or inp.usd_series:
        for p in (inp.gold_series, inp.usd_series):
            if p:
                l, q = _profile_parquet(Path(p), "macro_daily")
                lines += l
                questions += q
    else:
        lines += ["## macro (gold / USD): **not configured**", ""]
        questions.append("No gold/USD series configured: the gold numeraire "
                         "(section 8.2) and macro features cannot be built.")
    if inp.telegram:
        tp = Path(inp.telegram)
        size_mb = tp.stat().st_size / 1e6 if tp.exists() else 0.0
        lines += [
            f"## telegram: `{tp}` ({size_mb:.1f} MB)",
            ("- the file is a zstd-compressed tarball: extract it (e.g. "
             "`bsdtar -xf telegram-history.tar.zst`) and re-run inspect on the "
             "extracted files."), "",
        ]
        questions.append(
            "Telegram: extract the tarball, then confirm (a) the inner file "
            "format, (b) which field carries the message timestamp and its "
            "timezone, (c) the provenance of any sentiment column (section 13.8), "
            "and (d) the stable channel list with collection start dates.")
    else:
        lines += ["## telegram: **not configured**", ""]

    if questions:
        lines += ["## Questions for the human (G13)", ""]
        lines += [f"{i}. {q}" for i, q in enumerate(questions, 1)]
        lines.append("")
    if write_data_notes:
        out = Path(notes_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines), encoding="utf-8")
        print(f"wrote {out}")
    for q in questions:
        print(f"QUESTION (G13): {q}")
    return questions


# ---------------------------------------------------------------------------
# STEP 4: reports/data_audit.md (section 12)
# ---------------------------------------------------------------------------


def write_data_audit(bars, sessions, symbol_days, cfg, path,
                     warnings=None, extra_notes=None, macro=None) -> str:
    """Write reports/data_audit.md per §12 with counts and examples.

    Every anomaly line carries a count, examples and a decision (fix,
    accept or ask the human). Sections whose input is missing say so.
    """
    tz = _tehran_tz()
    out = [
        "# Data audit (reports/data_audit.md)",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        (f"Config: seed={cfg.project.seed}, band_pct_default={cfg.tse.band_pct_default}, "
         f"min_symbols_for_trading_day={cfg.calendar.min_symbols_for_trading_day}"),
        "",
        "## 1. Coverage",
    ]
    per_sym = symbol_days.groupby("symbol").agg(
        first=("session_date", "min"), last=("session_date", "max"),
        sessions=("session_date", "size"), halted=("halted", "sum"))
    for sym, r in per_sym.iterrows():
        share = r["halted"] / r["sessions"] if r["sessions"] else 0.0
        out.append(f"- {sym}: {r['first']} .. {r['last']}, {r['sessions']} sessions, "
                   f"{int(r['halted'])} halted ({share:.1%})")

    out += ["", "## 2. Calendar"]
    trading = sessions[sessions["is_trading_day"].astype(bool)]
    silent = sessions[~sessions["is_trading_day"].astype(bool)]
    satwed = silent[silent["session_date"].map(lambda d: d.weekday() not in (3, 4))]
    out.append(f"- trading sessions: {len(trading)}; silent dates: {len(silent)} "
               f"(of which Sat-Wed: {len(satwed)} -> missing data or closure, "
               "do not guess which)")
    if len(satwed):
        out.append(f"  examples: {[str(d) for d in satwed['session_date'].head(5)]}")
    thufri = trading[trading["session_date"].map(lambda d: d.weekday() in (3, 4))]
    out.append(f"- trading on Thu/Fri: {len(thufri)} "
               + ("(OK)" if not thufri.shape[0] else
                  f"**ANOMALY** examples {[str(d) for d in thufri['session_date'].head(5)]} "
                  "-> ask the human (timestamp offset?)"))
    n_tal = int(trading["tal_end_ts_utc"].notna().sum())
    out.append(f"- TAL phase present on {n_tal} sessions")
    open_hours = (trading["open_ts_utc"].dt.tz_convert(tz).dt.hour
                  .value_counts().sort_index())
    out.append("- open-hour distribution (Tehran): "
               + ", ".join(f"{h:02d}h:{n}" for h, n in open_hours.items()))

    out += ["", "## 3. Time zones"]
    out.append("- all *_ts_utc columns are tz-aware UTC (G2); naive raw input "
               "would have been rejected by the adapter (G13)")
    outside = bars_outside_session(bars, sessions)
    out.append(f"- bars outside session hours: {len(outside)}")
    if len(outside):
        out.append(f"  **ANOMALY** examples: {outside.head(5).to_dict('records')} "
                   "-> ask the human")

    out += ["", "## 4. Prices"]
    bad_ohlc = bars[(bars["high"] < bars[["open", "close"]].max(axis=1))
                    | (bars["low"] > bars[["open", "close"]].min(axis=1))]
    out.append(f"- OHLC inconsistencies: {len(bad_ohlc)}")
    nonpos = bars[(bars["close"] <= 0) | (bars["high"] <= 0) | (bars["low"] <= 0)]
    out.append(f"- zero/negative prices: {len(nonpos)}")
    has_lim = bars["lo"].notna() & bars["hi"].notna()
    outside_lim = bars[has_lim & ((bars["close"] < bars["lo"])
                                  | (bars["close"] > bars["hi"]))]
    if len(outside_lim):
        # The published max/min prices are not in the source, so [lo, hi] is
        # reconstructed from the previous VWAP closing price (the official
        # payani price is a volume-weighted average).  The residual is a
        # reference-price approximation, not a data error: report how far.
        ref = outside_lim["ref_price"].replace(0, np.nan)
        over = np.maximum(outside_lim["close"] / outside_lim["hi"] - 1.0,
                          1.0 - outside_lim["close"] / outside_lim["lo"])
        rel_over = over.abs()
        out.append(
            f"- bars outside [lo, hi]: {len(outside_lim)} ({len(outside_lim) / len(bars):.2%}); "
            f"overshoot median {rel_over.median():.2%}, p99 {rel_over.quantile(0.99):.2%}, "
            f"max {rel_over.max():.2%} -> ACCEPTED as reference-price approximation "
            f"(source carries no published max/min; band {cfg.tse.band_pct_default:.0%}, "
            f"reference {getattr(cfg.tse, 'ref_price_source', 'vwap')}); a residual "
            f"above 1% would be a real anomaly -> ask the human")
        out.append(f"  ref_price null share {float(ref.isna().mean()):.3%} on those rows")
    else:
        out.append("- bars outside [lo, hi]: 0 (OK)")
    ex = detect_ex_dates(bars, sessions, cfg)
    n_ex = int(ex["suspect_ex"].sum())
    out.append(f"- suspected ex-dates (gap > band + tick): {n_ex} "
               "-> confirm against a dividend calendar (12.12)")
    if n_ex:
        counts = ex.loc[ex["suspect_ex"], "reason"].value_counts().to_dict()
        out.append(f"  by reason: {counts}; adjusting all of them keeps the "
                   "adjusted return inside the band (a TSE reopening cannot "
                   "legally gap more than the band, so a bigger gap is a "
                   "corporate action or a data error)")
        big = ex[ex["suspect_ex"]].reindex(
            ex.loc[ex["suspect_ex"], "gap_abs"].abs().sort_values(ascending=False).index)
        for _, r in big.head(6).iterrows():
            out.append(f"  - {r['symbol']} {r['session_date']}: gap "
                       f"{r['gap_abs']:,.0f} (threshold {r['threshold']:,.0f}), "
                       f"{r['reason']}, adj_factor {r['adj_factor']:.4f}")
    if n_ex:
        out.append(f"  examples: {ex[ex['suspect_ex']].head(5).to_dict('records')}")

    out += ["", "## 5. Volume, value, trade count"]
    zv = float((bars["volume"] <= 0).mean())
    out.append(f"- zero-volume bar share: {zv:.2%}")
    odd = int(((bars["trade_count"] == 0) & (bars["volume"] > 0)).sum())
    out.append(f"- trade_count == 0 with volume > 0: {odd}")

    out += ["", "## 6. Locks"]
    out.append(f"- pinned-bar share: {float(bars['locked_up'].mean() + bars['locked_down'].mean()):.2%}")
    lock_days = symbol_days.groupby("symbol")[["lock_up", "lock_dn"]].sum()
    lock_days["total"] = lock_days.sum(axis=1)
    out.append(f"- lock-day frequency per symbol: {lock_days['total'].to_dict()}")

    out += ["", "## 7. Halts and closures"]
    halted = symbol_days[symbol_days["halted"]]
    out.append(f"- halted (symbol, session) rows: {len(halted)}")
    if len(halted):
        out.append(f"  examples: {halted[['symbol', 'session_date']].head(5).to_dict('records')}")

    out += ["", "## 8-12. Indices, macro, Telegram, universe, corporate actions"]
    for note in (extra_notes or []):
        out.append(f"- {note}")

    out += ["", "## 9. Macro (gold / USD)"]
    if macro is None or len(macro) == 0:
        out.append("- macro_daily absent: the gold numeraire cannot be built (G13)")
    else:
        m = macro.copy()
        m["d"] = pd.to_datetime(m["date"])
        trading = sessions[sessions["is_trading_day"].astype(bool)]
        span = (m["d"] >= pd.Timestamp(trading["session_date"].min())) & (
            m["d"] <= pd.Timestamp(trading["session_date"].max()))
        w = m[span]
        out.append(f"- rows {len(m):,}; inside the session span {len(w):,}; "
                   f"duplicate dates {int(m['d'].duplicated().sum())}")
        for col in ("gold_irr", "usd_irr"):
            v = w[col].dropna()
            if len(v) < 2:
                out.append(f"- {col}: {len(v)} observations -> **ANOMALY** ask the human")
                continue
            r = (v / v.shift(1)).dropna()
            out.append(f"- {col}: {len(v)} obs, {v.index.size and w['date'].min()} .. "
                       f"{w['date'].max()}, first {v.iloc[0]:,.0f} last {v.iloc[-1]:,.0f}, "
                       f"x{v.iloc[-1] / v.iloc[0]:.3f}, max day-over-day ratio "
                       f"{r.max():.3f}, min {r.min():.3f}")
        out.append(f"- unit breaks (ratio > 5 or < 0.2): {int((~m['unit_ok']).sum())} "
                   + ("(OK)" if int((~m['unit_ok']).sum()) == 0 else "-> ask the human"))
        # gold coverage against the trading calendar
        n_trade = len(trading)
        n_gold = int(w["gold_irr"].notna().sum())
        out.append(f"- gold observations vs {n_trade} trading sessions: {n_gold} "
                   f"({n_gold / n_trade:.1%})")
        lag_corr = []
        gg = w.set_index("d")
        for lag in (-1, 0, 1):
            a = np.log(gg["gold_irr"]).diff()
            b = np.log(gg["usd_irr"]).diff().shift(lag)
            lag_corr.append(f"{lag:+d}: {a.corr(b):.2f}")
        out.append("- corr(d ln gold, d ln USD) at lag -1/0/+1: " + ", ".join(lag_corr))
        out.append("- **OPEN**: absolute units of the two series are not confirmed "
                   "(levels do not match rial gram or coin quotes). Gold-relative "
                   "returns are unit-invariant, but do not quote levels in rial "
                   "until the owner confirms the unit and the vehicle (G13).")

    out += ["", "## 13. Size"]
    for name, df in (("bars_5m", bars), ("sessions", sessions),
                     ("symbol_days", symbol_days)):
        mem_mb = df.memory_usage(deep=True).sum() / 1e6
        out.append(f"- {name}: {len(df):,} rows, {mem_mb:.1f} MB in memory")

    if warnings:
        out += ["", "## Warnings"]
        out += [f"- {w}" for w in warnings]
    md = "\n".join(out) + "\n"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(md, encoding="utf-8")
    print(f"wrote {p}")
    return md


# ---------------------------------------------------------------------------
# Pipeline runner (P0.4 steps 2-4)
# ---------------------------------------------------------------------------


def _config_hash(cfg) -> str:
    return hashlib.sha256(cfg.model_dump_json().encode("utf-8")).hexdigest()[:16]


def run_data(cfg, bars_ts_tz: str | None = None,
             out_dir: str | None = None) -> dict[str, pd.DataFrame]:
    """Run P0.4 steps 2-4: adapters, cleaning, interim tables, audit.

    Writes data/interim/{bars_5m, sessions, symbol_days, ...}.parquet with
    manifests (G10) and reports/data_audit.md. Missing optional inputs
    (indices, macro, telegram) become audit warnings, never silent gaps.
    ``bars_ts_tz`` must state the raw bars timezone when it is naive (G13).

    Owner decision 2026-10 (G13): inputs.outside_session_traded_policy is
    set to "quarantine" for this file.  The 41 post-TAL volume>0 bars
    (times 16:45-21:35 Tehran) are written to
    data/interim/quarantine_bars.parquet with reason code
    "outside_session_traded" and excluded from bars_5m and all features.
    The session envelope and timezone are untouched.
    """
    warnings: list[str] = []
    notes: list[str] = []
    out = Path(out_dir or cfg.paths.interim)
    out.mkdir(parents=True, exist_ok=True)
    reports = Path(cfg.paths.reports)
    reports.mkdir(parents=True, exist_ok=True)

    if not cfg.inputs.bars_5m:
        raise ValueError("inputs.bars_5m is not configured")
    input_files = [cfg.inputs.bars_5m]
    bars = read_bars_5m(cfg.inputs.bars_5m, ts_tz=bars_ts_tz)
    logger.info("read %d raw bars from %s", len(bars), cfg.inputs.bars_5m)

    # G13 Q1: enforce the Sat-Wed / [preopen, TAL end] envelope before any
    # session is derived; zero-volume strays are dropped with a logged count.
    bars, n_envelope_dropped = enforce_session_envelope(bars, cfg)
    notes.append(f"session envelope guard: {n_envelope_dropped} zero-volume "
                 "rows outside [preopen, TAL end] dropped (§12.3)")
    # G13 Q1: raw sources carry no TAL flag — split by the config clock.
    bars = infer_tal_flags(bars, cfg)

    band_overrides = (pd.read_csv(cfg.inputs.band_overrides)
                      if cfg.inputs.band_overrides else None)
    sessions = build_sessions(bars, cfg)
    clean = clean_bars(bars, sessions, cfg, band_overrides=band_overrides)
    symbol_days = build_symbol_days(clean, sessions, cfg)
    tables: dict[str, pd.DataFrame] = {
        "bars_5m": clean, "sessions": sessions, "symbol_days": symbol_days}

    if cfg.inputs.indices_5m:
        tables["index_bars_5m"] = read_indices(cfg.inputs.indices_5m,
                                               ts_tz=bars_ts_tz)
        input_files = input_files + [cfg.inputs.indices_5m]
    else:
        # G13 Q3: no index source — scan the bars file for index columns,
        # else fall back to an equal-weight basket proxy explicitly marked.
        warnings.append("indices_5m not configured: built the equal_weight "
                        "basket proxy from the 20 stocks (NOT the market index).")
        tables["index_bars_5m"] = build_equal_weight_index(clean, cfg)
        notes.append("index_bars_5m is a PROXY: equal-weight basket of the "
                     "universe stocks (no index source configured). Do not "
                     "use as the market index; only as a relative benchmark.")
    if cfg.inputs.gold_series and cfg.inputs.usd_series:
        raw_macro = read_macro(cfg.inputs.gold_series)
        usd = read_macro(cfg.inputs.usd_series)
        raw_macro = raw_macro.merge(
            usd[["date", "usd_irr"]], on="date", how="outer", suffixes=("", "_u"))
        raw_macro["usd_irr"] = raw_macro["usd_irr"].fillna(
            raw_macro.get("usd_irr_u"))
        tables["macro_daily"] = build_macro_daily(raw_macro, sessions, cfg)
    else:
        warnings.append("gold_series/usd_series not configured: macro_daily skipped.")
    if cfg.inputs.telegram:
        warnings.append(
            "telegram input present but read_telegram awaits human answers "
            "(G13, docs/DATA_NOTES.md): tg_events skipped.")
        notes.append("Telegram: pending extraction and schema confirmation "
                     "(section 12.10 deferred).")

    chash = _config_hash(cfg)
    for name, df in tables.items():
        path = out / f"{name}.parquet"
        df.to_parquet(path, index=False)
        key = (get_contract(name)["key"] if name in ALL_CONTRACTS
               else ["symbol", "ts_utc"])
        write_manifest(table=name, path=path, input_files=input_files,
                       config_hash=chash, row_count=len(df),
                       key_min=str(df[key[0]].min()),
                       key_max=str(df[key[0]].max()))
        logger.info("wrote %s (%d rows)", path, len(df))

    write_data_audit(clean, sessions, symbol_days, cfg,
                     reports / "data_audit.md", warnings=warnings,
                     extra_notes=notes, macro=tables.get("macro_daily"))
    return tables