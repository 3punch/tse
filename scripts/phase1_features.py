"""PHASE 1 — daily feature engineering from 5-minute bars.

Memory discipline (16 GB): one symbol at a time, columns projected at read,
float32 everywhere, daily panel is ~28k rows.  polars is not installable in
this sandbox (no PyPI access), so pyarrow does the column projection and the
same guarantees hold by construction: nothing larger than one symbol
(~50k rows, ~2 MB) is ever resident.

Output: data/processed/features_stage1.parquet
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import jdatetime
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(".")
OUT = ROOT / "data" / "processed" / "features_stage1.parquet"
BAND = 0.05          # tse.band_pct_default, corrected in M0 (see docs/DATA_NOTES D2)
COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount", "Symbol"]

SECTOR = {
    "بپاس": "Bimeh", "تاپیکو": "Petrochemic", "خودرو": "Khodro",
    "شبندر": "Petrochemic", "شتران": "Petrochemic", "شستا": "Petrochemic",
    "شپنا": "Petrochemic", "فارس": "Petrochemic", "فملی": "Felez",
    "فولاد": "Felez", "مارون": "Petrochemic", "میدکو": "Felez",
    "وامید": "Bank", "وبملت": "Bank", "وغدیر": "Felez", "پارس": "Petrochemic",
    "پارسان": "Petrochemic", "کچاد": "Felez", "کگل": "Felez", "کگهر": "Felez",
    # Expanded live watch universe. Sectors are display/feature defaults only;
    # none of these names are in the frozen research panel.
    "دجابر": "Drug", "وبصادر": "Bank", "وتجارت": "Bank", "وزمین": "Bank",
    "وپارس": "Bank", "خساپا": "Khodro", "فخوز": "Felez", "کاوه": "Felez",
    "شبصیر": "Petrochemic", "شمس": "Energy", "زنگان": "Felez", "لوتوس": "Other",
    "سینرژی": "Other", "عیار": "GoldFund",
}


def daily_from_bars(path: str) -> pd.DataFrame:
    """One symbol: 5-minute bars -> one row per session, float32."""
    t = pq.read_table(path, columns=COLS).to_pandas()
    t["DateTime"] = pd.to_datetime(t["DateTime"])
    t = t.sort_values("DateTime")
    t["date"] = t["DateTime"].dt.normalize()
    t["tp"] = (t["High"] + t["Low"] + t["Close"]) / 3.0
    t["value"] = t["Volume"] * t["tp"]          # rial traded (value not in source)
    t["logret"] = np.log(t["Close"] / t["Close"].shift(1))
    # a bar belongs to a session only if the session actually traded
    traded = t[t["Volume"] > 0]

    g = t.groupby("date", sort=True)
    d = pd.DataFrame({
        "open": g["Open"].first(), "high": g["High"].max(),
        "low": g["Low"].min(), "close": g["Close"].last(),
        "volume": g["Volume"].sum(), "trade_count": g["TradeCount"].sum(),
        "value": g["value"].sum(),
        "rv_day": g["logret"].apply(lambda s: float((s ** 2).sum())),
        "rv_last1h": g["logret"].apply(lambda s: float((s.tail(12) ** 2).sum())),
        "n_bars": g["Close"].size(),
    })
    d["n_traded_bars"] = traded.groupby("date").size().reindex(d.index).fillna(0)
    # a session with no trade at all is a halt, not a flat day
    d = d[d["n_traded_bars"] > 0]
    d["vwap"] = d["value"] / d["volume"].replace(0, np.nan)
    return d


def main() -> None:
    files = sorted(glob.glob("final_5min/*.parquet"))
    print(f"{len(files)} symbol files")
    per_symbol: dict[str, pd.DataFrame] = {}
    for f in files:
        sym = os.path.basename(f)[:-8]
        d = daily_from_bars(f)
        d["symbol"] = sym
        per_symbol[sym] = d
        print(f"  {sym:8s} {len(d):5d} sessions  {d.index.min():%Y-%m-%d}..{d.index.max():%Y-%m-%d}")

    # ---- market-wide series (built from the daily closes we already have) --
    close = pd.DataFrame({s: d["close"] for s, d in per_symbol.items()})
    close = close.sort_index()
    ret = np.log(close).diff()
    index_ret = ret.mean(axis=1)                 # equal-weight proxy (no real index source)
    index_level = np.exp(index_ret.fillna(0).cumsum())

    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]).set_index("date")["gold_irr"]
    usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]).set_index("date")["usd_irr"]
    gold = gold[~gold.index.duplicated()].sort_index()
    usd = usd[~usd.index.duplicated()].sort_index()
    g_al = gold.reindex(close.index).ffill()
    u_al = usd.reindex(close.index).ffill()
    gold_ret = np.log(g_al).diff()
    usd_ret = np.log(u_al).diff()

    sector_of = {s: SECTOR.get(s, "NA") for s in close.columns}
    sector_mean_ret = pd.DataFrame({
        sec: ret[[s for s in close.columns if sector_of[s] == sec]].mean(axis=1)
        for sec in set(sector_of.values())
    })

    frames = []
    for sym, d in per_symbol.items():
        d = d.copy()
        r1 = np.log(d["close"]).diff()
        prev_vwap = d["vwap"].shift(1)
        prev_close = d["close"].shift(1)
        ref = prev_vwap.fillna(prev_close)
        hi_lim = ref * (1 + BAND)
        lo_lim = ref * (1 - BAND)

        out = pd.DataFrame(index=d.index)
        out["symbol"] = sym
        out["sector"] = sector_of[sym]
        # --- price and relative returns --------------------------------
        out["close"] = d["close"]
        out["ret_1d"] = r1
        out["log_ratio_gold"] = np.log(d["close"] / g_al)      # level, as spec asks
        out["log_ratio_usd"] = np.log(d["close"] / u_al)
        out["ret_vs_gold"] = r1 - gold_ret                     # stationary, usable
        out["ret_vs_usd"] = r1 - usd_ret
        out["ret_vs_index"] = r1 - index_ret
        out["ret_vs_sector"] = r1 - d.index.map(sector_mean_ret[sector_of[sym]])
        out["mom_5d_vs_gold"] = (np.log(d["close"] / d["close"].shift(5))
                                 - np.log(g_al / g_al.shift(5)))
        out["mom_20d_vs_gold"] = (np.log(d["close"] / d["close"].shift(20))
                                  - np.log(g_al / g_al.shift(20)))
        # --- microstructure -------------------------------------------
        rng = (d["high"] - d["low"]).replace(0, np.nan)
        out["close_loc"] = (d["close"] - d["low"]) / rng
        out["body_ratio"] = (d["close"] - d["open"]) / rng
        vol_sma20 = d["volume"].rolling(20, min_periods=5).mean()
        out["vol_ratio_20d"] = d["volume"] / vol_sma20.replace(0, np.nan)
        out["dist_to_up_limit"] = (hi_lim - d["close"]) / ref
        out["dist_to_dn_limit"] = (d["close"] - lo_lim) / ref
        out["is_locked_up"] = (d["low"] >= hi_lim - 1e-6).astype("float32")
        out["is_locked_dn"] = (d["high"] <= lo_lim + 1e-6).astype("float32")
        out["gap_open"] = np.log(d["open"] / prev_close)
        # --- volatility ------------------------------------------------
        out["vol_1d"] = np.sqrt(d["rv_day"])
        out["vol_1h"] = np.sqrt(d["rv_last1h"])
        out["vol_ratio_1h_1d"] = out["vol_1h"] / out["vol_1d"].replace(0, np.nan)
        out["rv_day"] = d["rv_day"]
        # --- liquidity --------------------------------------------------
        out["turnover_rial"] = d["value"]
        out["avg_trade_size"] = d["value"] / d["trade_count"].replace(0, np.nan)
        # --- calendar ---------------------------------------------------
        idx = pd.DatetimeIndex(d.index)
        out["weekday"] = idx.dayofweek.astype("int8")
        jd = [jdatetime.date.fromgregorian(date=x.date()) for x in idx]
        out["j_month"] = np.array([x.month for x in jd], dtype="int8")
        out["j_day"] = np.array([x.day for x in jd], dtype="int8")
        out["is_nowruz_window"] = np.array(
            [1.0 if (x.month == 12 and x.day >= 25) or (x.month == 1 and x.day <= 7) else 0.0
             for x in jd], dtype="float32")
        out["days_to_j_month_end"] = np.array(
            [(jdatetime.date(x.year, x.month, 1) + jdatetime.timedelta(days=31)).replace(day=1).toordinal()
             - x.toordinal() for x in jd], dtype="int16")
        frames.append(out.reset_index())

    panel = pd.concat(frames, ignore_index=True).rename(columns={"date": "session_date"})
    panel = panel.sort_values(["session_date", "symbol"]).reset_index(drop=True)

    # float32 for everything numeric (halves the footprint, matches the spec)
    for c in panel.columns:
        if panel[c].dtype == "float64":
            panel[c] = panel[c].astype("float32")
        elif panel[c].dtype == "int64":
            panel[c] = panel[c].astype("int32")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(OUT, index=False)

    num = panel.select_dtypes("number")
    print(f"\nwrote {OUT}")
    print(f"rows {len(panel):,}  symbols {panel['symbol'].nunique()}  "
          f"sessions {panel['session_date'].nunique()}  cols {len(panel.columns)}")
    print(f"date range {panel['session_date'].min():%Y-%m-%d} .. {panel['session_date'].max():%Y-%m-%d}")
    print(f"memory {panel.memory_usage(deep=True).sum()/1e6:.1f} MB")
    print("\nnull share per feature (top 8):")
    print((panel[num.columns].isna().mean().sort_values(ascending=False).head(8) * 100).round(2).to_string())
    print("\nfeature list:")
    print([c for c in panel.columns if c not in ("session_date", "symbol", "sector")])


if __name__ == "__main__":
    main()
