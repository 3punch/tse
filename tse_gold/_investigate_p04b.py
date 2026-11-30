"""P0.4 investigation part 2: gold/USD provenance + lag correlations (Q2)."""
from __future__ import annotations

from pathlib import Path

import polars as pl

REPO = Path(".").resolve()
PROJ = REPO.parent
RAW = PROJ / "data" / "raw"
CACHE = PROJ / ".cache" / "phase12"


def dret(s: pl.Series) -> pl.Series:
    return (s / s.shift(1)).log().drop_nulls()


def corr_at_lags(a: pl.DataFrame, b: pl.DataFrame, acol: str, bcol: str, label: str) -> None:
    """a,b have columns date + value. Report corr of log returns at lags -1/0/+1."""
    m = a.select("date", pl.col(acol).alias("a")).join(
        b.select("date", pl.col(bcol).alias("b")), on="date", how="inner"
    ).sort("date")
    m = m.with_columns(
        (pl.col("a") / pl.col("a").shift(1)).log().alias("ra"),
        (pl.col("b") / pl.col("b").shift(1)).log().alias("rb"),
    ).drop_nulls(["ra", "rb"])
    n = m.height
    print(f"  {label}: n={n}")
    for lag in (-1, 0, 1):
        mm = m.with_columns(pl.col("rb").shift(lag).alias("rb_l")).drop_nulls(["ra", "rb_l"])
        c = mm.select(pl.corr("ra", "rb_l")).item()
        print(f"    daily  lag {lag:+d}: corr={c:.4f}" if c is not None else f"    daily lag {lag:+d}: n/a")
    # weekly: resample to ISO week, last value
    w = m.with_columns(pl.col("date").dt.truncate("1w").alias("wk"))
    wk = w.group_by("wk").agg(pl.col("a").last(), pl.col("b").last()).sort("wk")
    wk = wk.with_columns(
        (pl.col("a") / pl.col("a").shift(1)).log().alias("ra"),
        (pl.col("b") / pl.col("b").shift(1)).log().alias("rb"),
    ).drop_nulls(["ra", "rb"])
    for lag in (-1, 0, 1):
        mm = wk.with_columns(pl.col("rb").shift(lag).alias("rb_l")).drop_nulls(["ra", "rb_l"])
        c = mm.select(pl.corr("ra", "rb_l")).item()
        print(f"    weekly lag {lag:+d}: corr={c:.4f}  (n={mm.height})" if c is not None else f"    weekly lag {lag:+d}: n/a")


print("=" * 72)
print("Q2  GOLD / USD PROVENANCE + CORRELATIONS")
print("=" * 72)

im = pl.read_parquet(RAW / "iran_market_daily.parquet").with_columns(
    pl.col("timestamp_tehran").dt.date().alias("date")
)
print(f"iran_market_daily: {im.height} rows, "
      f"{im['date'].min()} .. {im['date'].max()}")
for c in ["coin_emami_irr_close", "coin_bahar_irr_close", "gold_18k_irr_close",
          "gold_24k_irr_close", "mesghal_irr_close", "usd_irr_close",
          "gold_ounce_usd_close"]:
    nn = im.filter(pl.col(c).is_not_null()).height
    s = im[c].drop_nulls()
    print(f"  {c:24s} non_null={nn:5d}  min={s.min():.3e} max={s.max():.3e}")

# global gold in rial = ounce_usd * usd_irr (same file)
im = im.with_columns((pl.col("gold_ounce_usd_close") * pl.col("usd_irr_close")).alias("global_gold_irr"))

coin = im.select("date", "coin_emami_irr_close").drop_nulls()
g18 = im.select("date", "gold_18k_irr_close").drop_nulls()
gglob = im.select("date", "global_gold_irr").drop_nulls()

print("\nEmami coin (chosen G) vs other domestic/global gold series:")
corr_at_lags(coin, g18, "coin_emami_irr_close", "gold_18k_irr_close", "coin_emami vs gold_18k")
corr_at_lags(coin, gglob, "coin_emami_irr_close", "global_gold_irr", "coin_emami vs global_gold(ounce*usd)")

# old gold_daily.csv (the previously-used benchmark)
gd = RAW / "gold_daily.csv"
if gd.exists():
    old = pl.read_csv(gd, schema_overrides={"date": pl.Utf8}).select(
        pl.col("date").str.to_date("%Y-%m-%d"),
        pl.col(pl.read_csv(gd).columns[1]).cast(pl.Float64).alias("gold_irr"),
    )
    print(f"\nold gold_daily.csv: {old.height} rows, {old['date'].min()}..{old['date'].max()}, "
          f"col='{pl.read_csv(gd).columns[1]}'")
    corr_at_lags(coin, old, "coin_emami_irr_close", "gold_irr", "coin_emami vs OLD gold_daily.csv")

# Ayar_etf synthetic check
ay = CACHE / "Ayar_etf.csv"
if ay.exists():
    a = pl.read_csv(ay)
    print(f"\nAyar_etf.csv: {a.height} rows, close range {a['close'].min():.4f}..{a['close'].max():.4f} "
          f"-> flat ~100 => SYNTHETIC FIXTURE (never use, per owner)")
