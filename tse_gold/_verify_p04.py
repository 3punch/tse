"""Verify P0.4 outputs after make data."""
from __future__ import annotations

from pathlib import Path

import polars as pl

I = Path("data/interim")

sd = pl.read_parquet(I / "symbol_days.parquet")
print("symbol_days cols include corporate_action_suspect:",
      "corporate_action_suspect" in sd.columns)
susp = sd.filter(pl.col("corporate_action_suspect"))
print("corporate_action_suspect rows:", susp.height)

# band classification: all 22 are huge drops => outside any reconstructed band.
# Report how many have a reconstructed band available and whether the gap is inside it.
with pl.Config(tbl_rows=30, tbl_cols=-1, tbl_width_chars=150):
    print(susp.select("symbol", "session_date", "gap_ratio_ffill",
                      "ref_price", "limit_price_min", "limit_price_max",
                      "open_raw", "halted").sort(["symbol", "session_date"]))

# inside vs outside band: a suspect open is "inside band" if a reconstructed
# [lo,hi] exists AND open in [lo,hi]. With strict ref null on these rows,
# limits are null => all outside/!available.
have_limits = susp.filter(pl.col("limit_price_min").is_not_null())
print("\nsuspect rows WITH a reconstructed band:", have_limits.height)
print("suspect rows with NULL band (ref_price null):",
      susp.filter(pl.col("limit_price_min").is_null()).height)

# quarantine
q = pl.read_parquet(I / "quarantine_bars.parquet")
print("\nquarantine_bars rows:", q.height, "cols:", q.columns)
print(q["quarantine_reason"].value_counts().to_dicts())

# macro check: coin series
m = pl.read_parquet(I / "macro_daily.parquet")
print("\nmacro_daily rows:", m.height, m["date"].min(), "..", m["date"].max())
print("gold_irr range:", f"{m['gold_irr'].min():.3e}", f"{m['gold_irr'].max():.3e}")
print("usd_irr  range:", f"{m['usd_irr'].min():.3e}", f"{m['usd_irr'].max():.3e}")
print("unit_ok all true:", bool(m["unit_ok"].all()))
