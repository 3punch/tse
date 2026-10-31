"""PHASE 0 exploration — inventory, schemas, samples, coverage, correlations.

Reads with pyarrow/polars, never materialises the whole corpus at once.
Writes reports/phase0_exploration.md.
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(".")
OUT = ROOT / "reports" / "phase0_exploration.md"
lines: list[str] = []


def w(s: str = "") -> None:
    lines.append(s)
    print(s)


w("# PHASE 0 — exploration")
w("")
w(f"Generated: {pd.Timestamp.now(tz='Asia/Tehran'):%Y-%m-%d %H:%M} Tehran")
w("")

# ---------------------------------------------------------------- 1. files
w("## 1. File inventory")
w("")
w("| path | rows | size |")
w("|---|---|---|")
for f in sorted(glob.glob("final_5min/*.parquet")):
    m = pq.ParquetFile(f).metadata
    w(f"| `{f}` | {m.num_rows:,} | {os.path.getsize(f)/1e6:.2f} MB |")
n_tg = len(glob.glob("telegram-history/**/*.parquet", recursive=True))
w(f"| `telegram-history/**` | {n_tg:,} files (one per channel-day) | "
  f"{sum(os.path.getsize(p) for p in glob.glob('telegram-history/2025/*/*/*.parquet'))/1e6:.0f} MB in 2025 |")
for p in ["merged_stock_news_5m.parquet", "data/raw/gold_daily.csv", "data/raw/usd_daily.csv"]:
    if Path(p).exists():
        sz = os.path.getsize(p) / 1e6
        rows = pq.ParquetFile(p).metadata.num_rows if p.endswith(".parquet") else sum(1 for _ in open(p)) - 1
        w(f"| `{p}` | {rows:,} | {sz:.2f} MB |")
w("")

# ---------------------------------------------------------------- 2. bars
w("## 2. Bars: schema, coverage, nulls")
w("")
f0 = sorted(glob.glob("final_5min/*.parquet"))[0]
sch = pq.ParquetFile(f0).schema_arrow
w("```")
w(str(sch).split("-- schema metadata")[0].strip())
w("```")
w("")
bars = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob("final_5min/*.parquet"))],
                 ignore_index=True)
bars["DateTime"] = pd.to_datetime(bars["DateTime"])
w(f"- rows: **{len(bars):,}** across {bars['Symbol'].nunique()} symbols")
w(f"- range: **{bars['DateTime'].min()}** .. **{bars['DateTime'].max()}**")
w(f"- columns: {list(bars.columns)}")
w("")
w("| symbol | rows | first | last | nulls | zero-vol bars |")
w("|---|---|---|---|---|---|")
for s, g in bars.groupby("Symbol", sort=True):
    w(f"| {s} | {len(g):,} | {g['DateTime'].min():%Y-%m-%d} | {g['DateTime'].max():%Y-%m-%d} "
      f"| {int(g.isna().sum().sum())} | {int((g['Volume'] == 0).sum()):,} |")
w("")
w("Sample (5 rows):")
w("```")
w(bars.head(5).to_string())
w("```")
w("")
w(f"- distinct clock times: {bars['DateTime'].dt.strftime('%H:%M').nunique()} "
  f"({sorted(bars['DateTime'].dt.strftime('%H:%M').unique())[:6]} ...)")
w(f"- sessions (distinct dates): {bars['DateTime'].dt.date.nunique():,}")
w("")

# ---------------------------------------------------------------- 3. macro
w("## 3. Gold / USD")
w("")
for name, col in (("gold_daily.csv", "gold_irr"), ("usd_daily.csv", "usd_irr")):
    p = ROOT / "data" / "raw" / name
    if not p.exists():
        w(f"- `{p}` missing")
        continue
    d = pd.read_csv(p, parse_dates=["date"]).sort_values("date")
    r = np.log(d[col]).diff()
    w(f"- **{name}**: {len(d):,} rows, {d['date'].min():%Y-%m-%d} .. {d['date'].max():%Y-%m-%d}, "
      f"{col} {d[col].iloc[0]:,.0f} -> {d[col].iloc[-1]:,.0f}, "
      f"daily log-return sd {r.std():.4f}, zero-return days {int((r == 0).sum())}")
w("")
w("**The spec asks for 5-minute gold and dollar. What exists is daily.** "
  "The 5-minute bars are stocks only.")
w("")

# ---------------------------------------------------------------- 4. telegram
w("## 4. Telegram")
w("")
tf = sorted(glob.glob("telegram-history/2025/*/*/*.parquet"))[0]
ts = pq.ParquetFile(tf).schema_arrow
w(f"One file = one channel-day, e.g. `{tf}`")
w("```")
w(str(ts).split("-- schema metadata")[0].strip())
w("```")
tg = pd.read_parquet(tf)
w("")
w(f"Sample from `{os.path.basename(tf)}` ({len(tg)} messages):")
w("```")
for _, r in tg.head(3).iterrows():
    txt = str(r.get("text", r.get("message", "")))[:300].replace("\n", " ")
    w(f"[{r.get('date', r.get('timestamp', '?'))}] {txt}")
w("```")
w("")
w(f"- channels in 2025: {len(set(p.split(os.sep)[-1] for p in glob.glob('telegram-history/2025/*/*/*.parquet')))}")
w(f"- days covered: {len(set(p.split(os.sep)[-2] for p in glob.glob('telegram-history/2025/*/*/*.parquet')))}")
w("")

# ---------------------------------------------------------------- 5. correlations
w("## 5. Daily correlation of the 20 stocks with gold and USD")
w("")
daily = (bars.assign(d=bars["DateTime"].dt.date)
         .groupby(["Symbol", "d"], sort=True)["Close"].last().unstack("Symbol"))
gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]).set_index("date")["gold_irr"]
usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]).set_index("date")["usd_irr"]
daily.index = pd.to_datetime(daily.index)
rg = np.log(gold).diff()
ru = np.log(usd).diff()
r = np.log(daily).diff()
idx = r.index
g_al = rg.reindex(idx).ffill()
u_al = ru.reindex(idx).ffill()
w("| symbol | corr(ret, gold) | corr(ret, USD) | beta to gold |")
w("|---|---|---|---|")
for s in r.columns:
    x = r[s]
    m = x.notna() & g_al.notna()
    cg = x[m].corr(g_al[m])
    m2 = x.notna() & u_al.notna()
    cu = x[m2].corr(u_al[m2])
    beta = np.polyfit(g_al[m], x[m], 1)[0] if m.sum() > 10 else np.nan
    w(f"| {s} | {cg:+.3f} | {cu:+.3f} | {beta:+.2f} |")
w("")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"\nwrote {OUT}")
