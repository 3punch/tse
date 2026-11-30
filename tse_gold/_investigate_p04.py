"""P0.4 empirical investigation. Read-only. Establishes the real facts the
owner's decisions reference, before any code or report is written.

Run from the tse_gold directory with PYTHONPATH=src.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl

REPO = Path(".").resolve()
PROJ = REPO.parent  # tse_project
FINAL5 = PROJ / "final_5min"
RAW = PROJ / "data" / "raw"

GAP_LO, GAP_HI = 0.6, 1.6
TEHRAN = "Asia/Tehran"


def line(t=""):
    print(t)


# ---------------------------------------------------------------- Q1 gaps
def investigate_gaps() -> None:
    line("=" * 72)
    line("Q1  EXTREME OPENING GAPS  (rule: open/ref < 0.6 or > 1.6)")
    line("=" * 72)
    files = sorted(FINAL5.glob("*.parquet"))
    line(f"stock files: {len(files)}")

    # Column check: are there any published reference / allowed-price columns?
    cols0 = pl.read_parquet(files[0]).columns
    line(f"bar columns: {cols0}")
    pub = [c for c in cols0 if any(k in c.lower() for k in
           ("ref", "allow", "max", "min", "limit", "ceil", "floor", "base"))]
    line(f"published ref/max/min/limit columns present: {pub if pub else 'NONE'}")

    frames = []
    for f in files:
        df = pl.read_parquet(f).rename({
            "Symbol": "symbol", "DateTime": "dt_local", "Open": "open",
            "High": "high", "Low": "low", "Close": "close",
            "Volume": "volume", "TradeCount": "trade_count",
        })
        frames.append(df)
    raw = pl.concat(frames).with_columns(
        pl.col("dt_local").cast(pl.Datetime("us")),
        pl.col("dt_local").dt.date().alias("d"),
    )

    # Per symbol-day: first traded open and last traded close, over traded bars
    # inside 09:00-13:00 (same window as production).
    traded = raw.filter(
        (pl.col("volume") > 0)
        & (pl.col("dt_local").dt.time() >= dt.time(9, 0))
        & (pl.col("dt_local").dt.time() < dt.time(13, 0))
    )
    daily = (
        traded.group_by(["symbol", "d"]).agg(
            pl.col("open").sort_by("dt_local").first().alias("open_raw"),
            pl.col("close").sort_by("dt_local").last().alias("close_raw"),
            pl.len().alias("n_bars"),
        ).sort(["symbol", "d"])
    )

    # Definition A (production): ref = previous TRADING-session close, but only
    # if the immediately-previous grid row traded. Here the grid is the symbol's
    # own traded days, so "prev row" = previous traded day. Production nulls the
    # ref when the previous *calendar trading session* did not trade; on the
    # dense grid that means a halt/closed day in between breaks the ref. We
    # approximate production by using prev traded day but flagging whether there
    # was a calendar gap (missing trading day) between them.
    daily = daily.with_columns(
        pl.col("close_raw").shift(1).over("symbol").alias("prev_close"),
        pl.col("d").shift(1).over("symbol").alias("prev_d"),
        pl.col("n_bars").shift(1).over("symbol").alias("prev_n"),
    )
    daily = daily.with_columns(
        (pl.col("open_raw") / pl.col("prev_close")).alias("gap_ratio"),
        (pl.col("d") - pl.col("prev_d")).dt.total_days().alias("day_gap"),
    )

    gaps = daily.filter(
        pl.col("gap_ratio").is_not_null()
        & ((pl.col("gap_ratio") < GAP_LO) | (pl.col("gap_ratio") > GAP_HI))
    )
    line("")
    line(f"[Def B: ref = previous TRADED day's close, ffill across halts/closures]")
    line(f"  extreme gaps found: {gaps.height}")
    if gaps.height:
        gr = gaps["gap_ratio"]
        line(f"  gap_ratio min={gr.min():.4f} max={gr.max():.4f}")
        # how many follow a calendar day-gap (prev traded day not the adjacent day)
        # day_gap > 3 means a weekend+; we care about a trading-day gap. Report raw.
        line(f"  day_gap distribution (calendar days to previous traded day):")
        line(str(gaps["day_gap"].value_counts().sort("day_gap").to_dicts()))
        with pl.Config(tbl_rows=60, tbl_cols=-1, tbl_width_chars=180, fmt_str_lengths=40):
            line(str(gaps.select("symbol", "d", "prev_d", "day_gap",
                                 "prev_close", "open_raw", "gap_ratio",
                                 "n_bars", "prev_n").sort(["symbol", "d"])))

    # quantiles of the full gap_ratio distribution
    allr = daily.filter(pl.col("gap_ratio").is_not_null())["gap_ratio"]
    line("")
    line(f"[full gap_ratio distribution, n={allr.len()}]")
    line(f"  min={allr.min():.4f}  p01={allr.quantile(0.01):.4f}  "
         f"p50={allr.quantile(0.5):.4f}  p99={allr.quantile(0.99):.4f}  max={allr.max():.4f}")
    # how many extreme are adjacent (day_gap minimal for that symbol) vs after a gap
    line("")
    line("Shetaran (شتران) around 2025-03-08:")
    sh = daily.filter((pl.col("symbol") == "شتران")
                      & (pl.col("d") >= dt.date(2025, 3, 1))
                      & (pl.col("d") <= dt.date(2025, 3, 20)))
    with pl.Config(tbl_rows=40, tbl_cols=-1, tbl_width_chars=180):
        line(str(sh.select("symbol", "d", "prev_d", "day_gap", "prev_close",
                           "open_raw", "close_raw", "gap_ratio", "n_bars")))


investigate_gaps()
