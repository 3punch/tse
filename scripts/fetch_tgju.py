"""Fetch TGJU daily history for the gold complex.

TGJU exposes a summary table per indicator:
    https://api.tgju.org/v1/market/indicator/summary-table-data/{key}
returning rows of [open, low, high, close, change, change%, gregorian, jalali].

Keys used here
  sekee            Emami coin, rial
  sekeb            Bahar coin, rial
  coin_blubber     TGJU's own published bubble (premium over melt), rial
  geram18          18k gold, rial per gram  <- the GOLD benchmark
  gerami           1-gram coin (سکه گرمی), rial per coin (NOT 18k gold)
  mesghal          gold mesghal
  price_dollar_rl  USD/IRR
  ons              gold spot, USD/oz

Writes one parquet per key into data/raw/tgju/.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

import pandas as pd

OUT = Path("data/raw/tgju")
OUT.mkdir(parents=True, exist_ok=True)
H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
BASE = "https://api.tgju.org/v1/market/indicator/summary-table-data/"

KEYS = ["sekee", "sekeb", "coin_blubber", "geram18", "gerami", "mesghal",
        "price_dollar_rl", "ons"]


def clean_num(x: str) -> float:
    s = re.sub(r"<[^>]+>", "", str(x))
    s = s.replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return float("nan")


def fetch(key: str) -> pd.DataFrame | None:
    try:
        req = urllib.request.Request(BASE + key, headers=H)
        raw = urllib.request.urlopen(req, timeout=15).read()
        d = json.loads(raw)
    except Exception as e:                                    # noqa: BLE001
        print(f"  {key:16s} FAIL {type(e).__name__}: {str(e)[:50]}")
        return None
    recs = d.get("data") or []
    if not recs:
        print(f"  {key:16s} no rows")
        return None
    rows = []
    for r in recs:
        if len(r) < 7:
            continue
        rows.append({
            "date": pd.to_datetime(r[6], errors="coerce"),
            "open": clean_num(r[0]), "low": clean_num(r[1]),
            "high": clean_num(r[2]), "close": clean_num(r[3]),
            "change": clean_num(r[4]), "change_pct": clean_num(r[5]),
        })
    df = pd.DataFrame(rows).dropna(subset=["date"]).sort_values("date")
    df = df.drop_duplicates("date").set_index("date")
    df["key"] = key
    print(f"  {key:16s} {len(df):5d} rows  {df.index.min().date()} .. {df.index.max().date()}")
    return df


def main() -> None:
    print("fetching TGJU indicators")
    got = {}
    for k in KEYS:
        df = fetch(k)
        if df is not None and len(df):
            df.to_parquet(OUT / f"{k}.parquet")
            got[k] = df
        time.sleep(0.4)
    print(f"\nwrote {len(got)} series to {OUT}")
    if "sekee" in got:
        s = got["sekee"]
        print(f"\nEmami coin: {s.close.iloc[-1]:,.0f} rial on {s.index[-1].date()}")
    if "geram18" in got:
        g = got["geram18"]
        print(f"18k gold:   {g.close.iloc[-1]:,.0f} rial/gram on {g.index[-1].date()}")


if __name__ == "__main__":
    main()
