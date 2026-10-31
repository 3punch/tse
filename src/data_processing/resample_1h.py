"""
resample_1h.py
--------------
Phase 5 step 1: resample the 5-minute merged stock + news dataset into 1-hour bars.

For every ticker the 5-minute rows are folded into hourly buckets:
    OHLCV    : open=first, high=max, low=min, close=last, volume/trades summed
    news     : sentiment mean/std/min/max and positive/negative ratios averaged,
               article counts summed, channel count = max active in the hour,
               recency = minutes_since_news MINIMUM over the bucket (freshest
               article relative to the hour close)
    recency  : last_news_ts = most recent article inside the hour

Prompt-1 technical indicators and the next-hour targets are then rebuilt on the
hourly frame with baseline_stock_only.compute_technical_indicators_per_symbol,
so indicators/targets are defined on the timeframe being traded.

Finally flat candles are removed (|next-hour return| < --flat-threshold) so the
model is trained and scored on candles that actually moved.

Usage:
    python src/data_processing/resample_1h.py [--flat-threshold 0.0005]
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))

import baseline_stock_only as base  # noqa: E402  (Prompt-1 indicators + targets)

logger = logging.getLogger("resample_1h")

DEFAULT_SRC = REPO_ROOT / "merged_stock_news_5m.parquet"
DEFAULT_DST = REPO_ROOT / ".cache" / "phase5" / "merged_stock_news_1h.parquet"
DEFAULT_STATS = REPO_ROOT / ".cache" / "phase5" / "resample_1h_stats.json"

BAR = "1h"
FLAT_EPS = 1e-12

# 5-minute news columns -> hourly aggregation
NEWS_MEAN = ["news_sentiment_mean", "news_sentiment_std", "news_sentiment_views_weighted",
             "news_positive_ratio", "news_negative_ratio"]
NEWS_MIN = ["news_sentiment_min"]
NEWS_MAX = ["news_sentiment_max"]
NEWS_SUM = ["news_article_count"]
NEWS_CHANNEL_MAX = ["news_channel_count"]
RECENCY_MIN = ["minutes_since_news"]
def load_5m(path: Path) -> pd.DataFrame:
    import duckdb

    df = duckdb.connect().execute(
        "SELECT * FROM read_parquet(?)", [str(path).replace("\\", "/")]
    ).df()
    df["ts"] = pd.to_datetime(df["ts"])
    logger.info("Loaded %d 5-minute rows (%d tickers, %s .. %s)", len(df),
                df["symbol"].nunique(), df["ts"].min(), df["ts"].max())
    return df


def resample_symbol(g: pd.DataFrame, bar: str = BAR) -> pd.DataFrame:
    """Fold one ticker's 5-minute rows into `bar` bars (e.g. 1h / 1D)."""
    g = g.sort_values("ts").set_index("ts")
    g = g.assign(_n_5m=1)  # synthetic counter so empty buckets can be dropped
    agg = {
        "Open": "first", "High": "max", "Low": "min", "Close": "last",
        "Volume": "sum", "TradeCount": "sum", "category": "last",
        **{c: "mean" for c in NEWS_MEAN},
        **{c: "min" for c in NEWS_MIN},
        **{c: "max" for c in NEWS_MAX},
        **{c: "sum" for c in NEWS_SUM},
        **{c: "max" for c in NEWS_CHANNEL_MAX},
        **{c: "min" for c in RECENCY_MIN},
        "news_is_fresh": "max", "last_news_ts": "max", "_n_5m": "count",
    }
    have = [c for c in agg if c in g.columns] + ["_n_5m"]
    hour = g.resample(bar, label="left", closed="left").agg({c: agg[c] for c in have})
    hour = hour[hour["_n_5m"] > 0].drop(columns=["_n_5m"])
    hour.index.name = "ts"
    out = hour.reset_index()
    out.insert(0, "Symbol", g["symbol"].iloc[0] if "symbol" in g else None)
    return out


def build_1h(df5: pd.DataFrame, bar: str = BAR) -> pd.DataFrame:
    parts = [resample_symbol(g, bar) for _, g in df5.groupby("symbol", sort=False)]
    out = pd.concat(parts, ignore_index=True)
    out = out.rename(columns={"ts": "DateTime"})
    out = out.sort_values(["Symbol", "DateTime"]).reset_index(drop=True)
    logger.info("Resampled to %d %s bars across %d tickers (%s .. %s)", len(out), bar,
                out["Symbol"].nunique(), out["DateTime"].min(), out["DateTime"].max())
    return out


def add_features_and_targets(hour: pd.DataFrame) -> pd.DataFrame:
    """Prompt-1 indicators + next-hour targets on the hourly frame."""
    feat = base.compute_technical_indicators_per_symbol(hour)
    logger.info("Hourly feature frame: %d rows", len(feat))
    return feat


def flat_filter(feat: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """Keep only candles whose next move is material (|return| >= threshold)."""
    ret = feat["target_return"].abs()
    exact_flat = int((ret < FLAT_EPS).sum())
    keep = feat[ret >= threshold]
    logger.info("Flat-candle filter |return| >= %.6f: kept %d / %d rows "
                "(%d exactly flat)", threshold, len(keep), len(feat), exact_flat)
    return keep.reset_index(drop=True)
def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Resample the merged dataset to 1-hour bars.")
    p.add_argument("--src", default=str(DEFAULT_SRC))
    p.add_argument("--dst", default=str(DEFAULT_DST))
    p.add_argument("--stats", default=str(DEFAULT_STATS))
    p.add_argument("--flat-threshold", type=float, default=0.0005,
                   help="drop candles whose next-hour |return| is below this")
    p.add_argument("--no-filter", action="store_true", help="keep every candle")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    t0 = time.time()
    df5 = load_5m(Path(args.src))
    hour = build_1h(df5)
    feat = add_features_and_targets(hour)
    n_raw = len(feat)
    if not args.no_filter:
        feat = flat_filter(feat, args.flat_threshold)
    feat = feat.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)

    dst = Path(args.dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    feat.to_parquet(dst, index=False)

    stats: Dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": str(args.src), "output": str(dst), "bar": BAR,
        "rows_5m": int(len(df5)), "rows_1h_before_filter": int(n_raw),
        "rows_after_flat_filter": int(len(feat)),
        "flat_threshold": 0.0 if args.no_filter else args.flat_threshold,
        "tickers": int(feat["Symbol"].nunique()),
        "span": [str(feat["DateTime"].min()), str(feat["DateTime"].max())],
        "up_share_pct": round(float((feat["target_direction"] > 0.5).mean() * 100), 3),
        "columns": list(feat.columns),
        "elapsed_seconds": round(time.time() - t0, 1),
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    print("\n" + "=" * 86)
    print("  1H RESAMPLE + FLAT-CANDLE FILTER")
    print("=" * 86)
    print(f"  5-minute rows        : {stats['rows_5m']:,}")
    print(f"  1H rows (pre-filter) : {stats['rows_1h_before_filter']:,}")
    print(f"  1H rows (post-filter): {stats['rows_after_flat_filter']:,} "
          f"(threshold {stats['flat_threshold']})")
    print(f"  Tickers              : {stats['tickers']}")
    print(f"  Span                 : {stats['span'][0]} .. {stats['span'][1]}")
    print(f"  Up-candle share      : {stats['up_share_pct']:.2f}%")
    print(f"  Output               : {dst}")
    print(f"  elapsed              : {stats['elapsed_seconds']}s")
    print("=" * 86 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())