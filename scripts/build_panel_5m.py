"""Build the 5-minute panel for 22 assets: 20 stocks + gold + USD.

Everything in rial, aligned on the TSE session clock (09:00–12:30), so the model
can compare a stock with gold and USD at the same instant.

gold_rial = ons_usd x usd_toman x 10000 / 31.1035 x 0.75   (18k, per gram)
usd_rial  = usd_toman x 10000

Output: data/processed/panel_5m.parquet
        columns: ts, session_date, symbol, close, volume, value, ret1
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("data/processed/panel_5m.parquet")
OZ_G = 31.1035
G18_FINE = 0.75
OPEN, CLOSE = "09:00", "12:30"


def stock_bars() -> pd.DataFrame:
    rows = []
    for f in sorted(glob.glob("final_5min/*.parquet")):
        sym = os.path.basename(f)[:-8]
        t = pd.read_parquet(f, columns=["DateTime", "Close", "Volume"])
        t["ts"] = pd.to_datetime(t["DateTime"])
        hm = t["ts"].dt.strftime("%H:%M")
        t = t[(hm >= OPEN) & (hm <= CLOSE)]
        if t.empty:
            continue
        t["symbol"] = sym
        t["value"] = t["Close"] * t["Volume"]
        rows.append(t.rename(columns={"Close": "close", "Volume": "volume"})
                     [["ts", "symbol", "close", "volume", "value"]])
    return pd.concat(rows, ignore_index=True)


def macro_bars() -> pd.DataFrame:
    g = pd.read_parquet("data/raw/gold_dollar_5m.parquet",
                        columns=["timestamp_tehran", "gold_usd_close", "usd_toman_close"])
    g["ts"] = pd.to_datetime(g["timestamp_tehran"]).dt.tz_localize(None)
    g = g.dropna(subset=["gold_usd_close"]).sort_values("ts")
    # USD/toman is missing before 2022-01-09: forward-fill is NOT allowed here
    # (that would invent intraday USD moves), so those bars are dropped.
    g = g.dropna(subset=["usd_toman_close"])
    g["gold"] = g["gold_usd_close"] * g["usd_toman_close"] * 10000 / OZ_G * G18_FINE
    g["usd"] = g["usd_toman_close"] * 10000
    long = []
    for col in ("gold", "usd"):
        d = g[["ts", col]].rename(columns={col: "close"})
        d["symbol"] = "GOLD" if col == "gold" else "USD"
        d["volume"] = np.nan
        d["value"] = np.nan
        long.append(d)
    return pd.concat(long, ignore_index=True)


def main() -> None:
    s = stock_bars()
    m = macro_bars()
    df = pd.concat([s, m], ignore_index=True).sort_values(["symbol", "ts"])
    df["session_date"] = df["ts"].dt.normalize()
    hm = df["ts"].dt.strftime("%H:%M")
    df = df[(hm >= OPEN) & (hm <= CLOSE)]
    df["ret1"] = df.groupby("symbol")["close"].pct_change()
    df = df.dropna(subset=["close"])
    for c in ("close", "volume", "value", "ret1"):
        df[c] = df[c].astype("float32")
    df.to_parquet(OUT, index=False)
    print(f"wrote {OUT}")
    print(f"  {len(df):,} rows | {df.symbol.nunique()} assets | "
          f"{df.session_date.nunique()} sessions")
    print(f"  {df.ts.min()} .. {df.ts.max()}")
    print("\nrows per asset:")
    print(df.symbol.value_counts().head(5).to_string())
    print(f"  ... {df.symbol.nunique()} total")
    print("\nbars per session (median):",
          int(df.groupby("session_date").size().median()))


if __name__ == "__main__":
    main()
