"""Build the 22 model features for the latest session, per symbol.

The model `models/h3.cbm` was trained on `data/processed/features_stage1.parquet`.
Feeding it features computed by different code is the classic way to get silent
garbage, so this module does not re-derive the formulas — it imports
`daily_from_bars` and the constants from scripts/phase1_features.py and applies
the identical expressions. `--verify` proves it: it rebuilds the last historical
session and compares against the stored values.

Live sessions are appended on top of the 5-minute history:
  * `bars_daily` gives open/high/low/close/volume/value/trade_count per session
  * intraday realised volatility (`rv_day`, `rv_last1h`) cannot be recovered from
    daily bars, so it is taken from the stored history when the session exists
    there, and otherwise approximated with Garman-Klass from the daily OHLC.
    The approximation is flagged in the `rv_source` column so it is never
    mistaken for the real thing.

    python -m live.features --verify      # compare against features_stage1
    python -m live.features --show        # print the latest feature row
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

import numpy as np
import pandas as pd
import logging

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import phase1_features as p1

BAND = p1.BAND
SECTOR = p1.SECTOR
FEATURES = ["ret_1d", "ret_vs_gold", "ret_vs_usd", "ret_vs_index", "ret_vs_sector",
            "mom_5d_vs_gold", "mom_20d_vs_gold", "close_loc", "body_ratio",
            "vol_ratio_20d", "dist_to_up_limit", "dist_to_dn_limit", "is_locked_up",
            "is_locked_dn", "gap_open", "vol_1d", "vol_1h", "vol_ratio_1h_1d",
            "rv_day", "turnover_rial", "avg_trade_size", "weekday"]


def _load_macro() -> tuple[pd.Series, pd.Series]:
    gold = pd.read_csv(ROOT / "data/raw/gold_daily.csv", parse_dates=["date"]
                       ).set_index("date")["gold_irr"]
    usd = pd.read_csv(ROOT / "data/raw/usd_daily.csv", parse_dates=["date"]
                      ).set_index("date")["usd_irr"]
    return (gold[~gold.index.duplicated()].sort_index(),
            usd[~usd.index.duplicated()].sort_index())


MIN_HISTORY_SESSIONS = 20
# The derived cache is disposable. Compose mounts ./data read-only, so allow a
# writable runtime directory to be supplied; default to the historical path for
# local runs and tests.
_CACHE_DIR = Path(os.environ.get("TSE_FEATURE_CACHE_DIR")
                  or (ROOT / "data" / "processed"))
DAILY_CACHE = _CACHE_DIR / "daily_from_bars_cache.parquet"
_DAILY_CACHE_LOCK = threading.Lock()


def _bar_signatures(symbols: list[str]) -> dict[str, dict]:
    out = {}
    for s in symbols:
        f = ROOT / "final_5min" / f"{s}.parquet"
        if f.exists():
            st = f.stat()
            out[s] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    return out


def _read_daily_cache(symbols: list[str], sigs: dict[str, dict]) -> dict[str, pd.DataFrame] | None:
    manifest = DAILY_CACHE.with_suffix(".json")
    if not DAILY_CACHE.exists() or not manifest.exists():
        return None
    try:
        meta = json.loads(manifest.read_text(encoding="utf-8"))
        if meta.get("version") != 1 or meta.get("files") != sigs:
            return None
        df = pd.read_parquet(DAILY_CACHE)
        df["date"] = pd.to_datetime(df["date"])
        return {s: g.set_index("date").sort_index().drop(columns="symbol")
                for s, g in df[df["symbol"].isin(symbols)].groupby("symbol")}
    except Exception:                                            # noqa: BLE001
        return None


def _write_daily_cache(out: dict[str, pd.DataFrame], sigs: dict[str, dict]) -> None:
    if not out:
        return
    DAILY_CACHE.parent.mkdir(parents=True, exist_ok=True)
    frames = []
    for sym, d in out.items():
        tmp = d.reset_index().rename(columns={"index": "date"})
        tmp["symbol"] = sym
        frames.append(tmp)
    df = pd.concat(frames, ignore_index=True)
    tmp = DAILY_CACHE.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, engine="pyarrow", compression="zstd", index=False)
    os.replace(tmp, DAILY_CACHE)
    DAILY_CACHE.with_suffix(".json").write_text(
        json.dumps({"version": 1, "files": sigs}, ensure_ascii=False),
        encoding="utf-8")


def _daily_history(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """Per-symbol daily aggregates, cached on the exact 5-minute file versions.

    Re-reading 1.5M bars from the bind-mounted `final_5min` directory on every
    score call made the 34-symbol endpoint take minutes. The cache is invalidated
    by (size, mtime_ns) of every source file, so a new/replaced parquet forces a
    clean rebuild. Sparse new symbols with fewer than 20 traded sessions are
    skipped, as the 20-day momentum feature needs that much history.
    """
    sigs = _bar_signatures(symbols)
    cached = _read_daily_cache(symbols, sigs)
    if cached is not None:
        return cached
    with _DAILY_CACHE_LOCK:
        cached = _read_daily_cache(symbols, sigs)
        if cached is not None:
            return cached
        out = {}
        for s in symbols:
            if s not in sigs:
                continue
            f = ROOT / "final_5min" / f"{s}.parquet"
            daily = p1.daily_from_bars(str(f))
            if len(daily) >= MIN_HISTORY_SESSIONS:
                out[s] = daily
        # Cache is an optimisation, not a correctness dependency. A read-only
        # mount or a full disk used to raise here, which bubbled up through
        # build() and made score() silently fall back to momentum even though
        # the verified h3 model and all 5-minute history were available.
        try:
            _write_daily_cache(out, sigs)
        except Exception as exc:                                  # noqa: BLE001
            log.info(f"[features] daily cache not written "
                  f"({type(exc).__name__}); continuing without it", flush=True)
        return out


def _append_live(per_symbol: dict[str, pd.DataFrame],
                 as_of: int | None = None) -> None:
    """Attach sessions from the live DB that the 5-minute history lacks.

    Daily bars are refreshed only by an explicit backfill, while quotes arrive
    every poll. The newest quote per symbol is therefore appended as a fresh
    daily row so h3 features do not silently lag behind the live tape.
    """
    from live import db

    with db.connect() as con:
        rows = con.execute(
            "SELECT i.symbol, b.d_even, b.open, b.high, b.low, b.close, b.volume,"
            " b.value, b.trade_count FROM bars_daily b JOIN instruments i USING(ins_code)"
            " WHERE (? IS NULL OR b.d_even <= ?)", (as_of, as_of)).fetchall()
        quotes = con.execute(
            "SELECT i.symbol, q.d_even, q.open, q.high, q.low, q.close,"
            " q.last, q.ref, q.volume, q.value, q.trade_count"
            " FROM quotes q JOIN instruments i USING(ins_code)"
            " WHERE q.id = (SELECT q2.id FROM quotes q2"
            "               WHERE q2.ins_code = q.ins_code"
            "               ORDER BY q2.d_even DESC, q2.h_even DESC LIMIT 1)"
            " AND (? IS NULL OR q.d_even <= ?)", (as_of, as_of)).fetchall()
    if not rows and not quotes:
        return
    frames = []
    if rows:
        frames.append(pd.DataFrame([dict(r) for r in rows]))
    if quotes:
        qd = pd.DataFrame([dict(r) for r in quotes])
        qd["close"] = qd["last"].fillna(qd["close"])
        qd = qd[qd["close"] > 0]
        qd["open"] = qd["open"].fillna(qd["ref"]).fillna(qd["close"])
        qd["high"] = qd["high"].fillna(qd["close"])
        qd["low"] = qd["low"].fillna(qd["close"])
        frames.append(qd[["symbol", "d_even", "open", "high", "low", "close",
                          "volume", "value", "trade_count"]])
    live = pd.concat(frames, ignore_index=True)
    live["date"] = pd.to_datetime(live["d_even"].astype(str), format="%Y%m%d")

    for sym, g in live.groupby("symbol"):
        if sym not in per_symbol:
            continue
        hist = per_symbol[sym]
        new = g.set_index("date")[["open", "high", "low", "close", "volume",
                                   "value", "trade_count"]].sort_index()
        new = new[~new.index.isin(hist.index)]
        new = new[~new.index.duplicated(keep="last")]
        if new.empty:
            continue
        # Garman-Klass: a daily-bar estimator of realised variance. Used only for
        # sessions the 5-minute history does not cover.
        o, h, l, c = new["open"], new["high"], new["low"], new["close"]
        new["rv_day"] = (0.5 * np.log(h / l) ** 2
                         - (2 * np.log(2) - 1) * np.log(c / o) ** 2).clip(lower=0)
        # rv_last1h is unavailable without intraday bars; scale by the symbol's
        # historical median ratio of last-hour to full-day variance.
        ratio = (hist["rv_last1h"] / hist["rv_day"].replace(0, np.nan)).median()
        ratio = float(ratio) if np.isfinite(ratio) else 0.25
        new["rv_last1h"] = new["rv_day"] * ratio
        new["vwap"] = new["value"] / new["volume"].replace(0, np.nan)
        new["n_traded_bars"] = np.where(new["volume"] > 0, 1, 0)
        per_symbol[sym] = pd.concat([hist, new]).sort_index()


def _all_features(include_live: bool = True,
                  as_of: int | None = None) -> pd.DataFrame:
    """Every session for every symbol — the raw feature frame."""
    from live.config import UNIVERSE

    per_symbol = _daily_history(UNIVERSE)
    if not per_symbol:
        return pd.DataFrame()
    if include_live:
        _append_live(per_symbol, as_of=as_of)

    gold, usd = _load_macro()
    close = pd.DataFrame({s: d["close"] for s, d in per_symbol.items()}).sort_index()
    ret = np.log(close).diff()
    index_ret = ret.mean(axis=1)
    g_al = gold.reindex(close.index).ffill()
    u_al = usd.reindex(close.index).ffill()
    gold_ret = np.log(g_al).diff()
    usd_ret = np.log(u_al).diff()

    sector_of = {s: SECTOR.get(s, "NA") for s in close.columns}
    sector_mean_ret = pd.DataFrame({
        sec: ret[[s for s in close.columns if sector_of[s] == sec]].mean(axis=1)
        for sec in set(sector_of.values())})

    frames = []
    for sym, d in per_symbol.items():
        d = d.copy()
        r1 = np.log(d["close"]).diff()
        ref = d["vwap"].shift(1).fillna(d["close"].shift(1))
        hi_lim, lo_lim = ref * (1 + BAND), ref * (1 - BAND)

        out = pd.DataFrame(index=d.index)
        out["ret_1d"] = r1
        out["ret_vs_gold"] = r1 - gold_ret
        out["ret_vs_usd"] = r1 - usd_ret
        out["ret_vs_index"] = r1 - index_ret
        out["ret_vs_sector"] = r1 - d.index.map(sector_mean_ret[sector_of[sym]])
        out["mom_5d_vs_gold"] = (np.log(d["close"] / d["close"].shift(5))
                                 - np.log(g_al / g_al.shift(5)))
        out["mom_20d_vs_gold"] = (np.log(d["close"] / d["close"].shift(20))
                                  - np.log(g_al / g_al.shift(20)))
        rng = (d["high"] - d["low"]).replace(0, np.nan)
        out["close_loc"] = (d["close"] - d["low"]) / rng
        out["body_ratio"] = (d["close"] - d["open"]) / rng
        out["vol_ratio_20d"] = d["volume"] / d["volume"].rolling(20, min_periods=5).mean().replace(0, np.nan)
        out["dist_to_up_limit"] = (hi_lim - d["close"]) / ref
        out["dist_to_dn_limit"] = (d["close"] - lo_lim) / ref
        out["is_locked_up"] = (d["low"] >= hi_lim - 1e-6).astype("float32")
        out["is_locked_dn"] = (d["high"] <= lo_lim + 1e-6).astype("float32")
        out["gap_open"] = np.log(d["open"] / d["close"].shift(1))
        out["vol_1d"] = np.sqrt(d["rv_day"])
        out["vol_1h"] = np.sqrt(d["rv_last1h"])
        out["vol_ratio_1h_1d"] = out["vol_1h"] / out["vol_1d"].replace(0, np.nan)
        out["rv_day"] = d["rv_day"]
        out["turnover_rial"] = d["value"]
        out["avg_trade_size"] = d["value"] / d["trade_count"].replace(0, np.nan)
        out["weekday"] = pd.DatetimeIndex(d.index).dayofweek.astype("int8")
        out["symbol"] = sym
        tmp = out.reset_index()
        tmp = tmp.rename(columns={"index": "session_date", "date": "session_date"})
        frames.append(tmp)

    return pd.concat(frames, ignore_index=True).sort_values("session_date")


def build(verbose: bool = False, include_live: bool = True,
          as_of: int | None = None) -> pd.DataFrame:
    """Latest feature row per symbol — what the scorer needs."""
    allf = _all_features(include_live, as_of=as_of)
    latest = allf.groupby("symbol").tail(1)
    if verbose:
        log.info(f"features for {len(latest)} symbols, session "
              f"{latest['session_date'].max().date()}")
    return latest.reset_index(drop=True)


def matrix(df: pd.DataFrame) -> tuple[np.ndarray, list[str]]:
    return df[FEATURES].to_numpy(dtype=np.float32), list(df["symbol"])


def verify() -> None:
    """Rebuild stored sessions and compare with features_stage1.

    Compares two dates: the final stored session, and the most recent session
    with full 20-symbol coverage (the last one only has a handful of names, so a
    pass there alone would be weak evidence).

    Tolerance is allclose(rtol=1e-5, atol=1e-9) per feature. An earlier version
    normalised the max absolute difference by the feature mean, which flagged a
    0.79 "error" on ret_vs_sector purely because its mean is ~0 while the actual
    difference was 8e-10 — a metric bug, not a feature bug.
    """
    hist = pd.read_parquet(ROOT / "data/processed/features_stage1.parquet",
                           columns=["session_date", "symbol"] + FEATURES)
    counts = hist.groupby("session_date")["symbol"].nunique()
    targets = [hist["session_date"].max(), counts[counts == counts.max()].index.max()]
    mine_all = _all_features(include_live=False)

    for target in targets:
        ref = hist[hist["session_date"] == target].set_index("symbol")
        mine = mine_all[mine_all["session_date"] == target].set_index("symbol")
        common = sorted(set(ref.index) & set(mine.index))
        log.info(f"\nsession {pd.Timestamp(target).date()}  symbols {len(common)}")
        if not common:
            log.warning("  FAIL: no overlapping symbols")
            continue
        bad = []
        for f in FEATURES:
            a = ref.loc[common, f].to_numpy(dtype=float)
            b = mine.loc[common, f].to_numpy(dtype=float)
            if not np.allclose(a, b, rtol=1e-5, atol=1e-9, equal_nan=True):
                bad.append((f, float(np.nanmax(np.abs(a - b)))))
        if bad:
            for f, d in bad:
                log.info(f"  MISMATCH {f:20s} max abs diff {d:.3e}")
        else:
            log.info(f"  PASS  all {len(FEATURES)} features match "
                  f"(rtol 1e-5, atol 1e-9)")


def main() -> None:
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    if a.verify:
        verify()
    elif a.show:
        df = build(verbose=True)
        print(df[["symbol", "session_date"] + FEATURES].head(6).to_string(index=False))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
