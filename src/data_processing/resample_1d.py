"""
resample_1d.py
--------------
Phase 6 step 1: resample the 5-minute merged stock + news dataset into DAILY bars
and rebuild the Prompt-1 indicator stack on the daily timeframe.

Per ticker the 5-minute rows are folded into calendar-day buckets (identical
aggregation rules to resample_1h.py, only the bar width changes):
    OHLCV  : open=first, high=max, low=min, close=last, volume/trades summed
    news   : sentiment mean/std/min/max and positive/negative ratios averaged,
             article counts summed, channel count = max active in the day,
             recency = minutes_since_news MINIMUM over the day
Targets are then rebuilt on the daily frame (next-session return/direction) and
zero-movement daily bars are dropped.

Usage:
    python src/data_processing/resample_1d.py [--flat-threshold 0.005]
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
sys.path.insert(0, str(REPO_ROOT / "src" / "data_processing"))

import resample_1h as r1h  # noqa: E402  (shared aggregation + indicator builder)
import baseline_stock_only as base  # noqa: E402

logger = logging.getLogger("resample_1d")

BAR = "1D"
DEFAULT_SRC = REPO_ROOT / "merged_stock_news_5m.parquet"
DEFAULT_DST = REPO_ROOT / ".cache" / "phase6" / "merged_stock_news_1d.parquet"
DEFAULT_STATS = REPO_ROOT / ".cache" / "phase6" / "resample_1d_stats.json"


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Resample the merged dataset to daily bars.")
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--dst", default=str(DEFAULT_DST))
    ap.add_argument("--stats", default=str(DEFAULT_STATS))
    ap.add_argument("--flat-threshold", type=float, default=0.005,
                    help="drop sessions whose next-day |return| is below this")
    ap.add_argument("--no-filter", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    t0 = time.time()
    df5 = r1h.load_5m(Path(args.src))
    day = r1h.build_1h(df5, bar=BAR)
    feat = base.compute_technical_indicators_per_symbol(day)
    n_raw = len(feat)
    if not args.no_filter:
        feat = r1h.flat_filter(feat, args.flat_threshold)
    feat = feat.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)

    dst = Path(args.dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    feat.to_parquet(dst, index=False)

    stats: Dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": str(args.src), "output": str(dst), "bar": "1d",
        "rows_5m": int(len(df5)), "rows_1d_before_filter": int(n_raw),
        "rows_after_flat_filter": int(len(feat)),
        "flat_threshold": 0.0 if args.no_filter else args.flat_threshold,
        "tickers": int(feat["Symbol"].nunique()),
        "trading_days": int(feat["DateTime"].nunique()),
        "span": [str(feat["DateTime"].min()), str(feat["DateTime"].max())],
        "up_share_pct": round(float((feat["target_direction"] > 0.5).mean() * 100), 3),
        "mean_abs_next_return_pct": round(float(feat["target_return"].abs().mean() * 100), 4),
        "elapsed_seconds": round(time.time() - t0, 1),
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    print("\n" + "=" * 86)
    print("  DAILY RESAMPLE + FLAT-CANDLE FILTER")
    print("=" * 86)
    print(f"  5-minute rows        : {stats['rows_5m']:,}")
    print(f"  Daily rows (pre)     : {stats['rows_1d_before_filter']:,}")
    print(f"  Daily rows (post)    : {stats['rows_after_flat_filter']:,} "
          f"(threshold {stats['flat_threshold']})")
    print(f"  Tickers / days       : {stats['tickers']} / {stats['trading_days']}")
    print(f"  Span                 : {stats['span'][0]} .. {stats['span'][1]}")
    print(f"  Up-session share     : {stats['up_share_pct']:.2f}%")
    print(f"  Mean |next-day ret|  : {stats['mean_abs_next_return_pct']:.3f}%")
    print(f"  Output               : {dst}")
    print("=" * 86 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())