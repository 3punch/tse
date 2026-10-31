"""
phase8_dataset.py
-----------------
Phase 8 step 1: build the MULTI-YEAR daily dataset with TSE microstructure
features, and define a strictly out-of-sample chronological split.

Split policy (no test-set peeking anywhere downstream)
-----------------------------------------------------
    TRAIN : 2021-03-27 .. 2024-06-30   (fit the model + tune hyper-parameters)
    VALID : 2024-07-01 .. 2024-12-31   (select hyper-parameters AND thresholds)
    TEST  : 2025-01-01 .. 2025-12-31   (241 sessions - REPORT ONLY)

DATA CAVEATS (important, please read)
-------------------------------------
1. The 5-minute candle store `final_5min/` covers 2021-03-27 .. 2026-09-23.
   There is NO price data before 2021, so the requested "2016-2025" range is
   impossible; the usable multi-year window is 2021-03-27 .. 2025-12-31.

2. Telegram news exists ONLY for 2016 and 2025 (`telegram-history/` has 2016-06..08
   and 2025-01..12; nothing for 2021-2024). The Phase-7 merged file was therefore
   built for the 2025 window only. Including news by default would leak a signal
   that exists only in the test year, so the default dataset is
   STOCK + MICROSTRUCTURE only, and `--with-news` is available for the ablation
   with an explicit mismatch warning.

MICROSTRUCTURE FEATURES -- WHAT IS REAL vs WHAT IS A PROXY
----------------------------------------------------------
REAL (exactly computable from OHLCV + TradeCount):
    vol_ratio_30, trade_size_avg, mfi_14, cmf_20, amihud_illiq_20,
    corwin_schultz_spread, hl_range_pct, close_location

PROXY (labelled as such; the true TSE field is NOT in our source data):
    buyer_power_ratio, net_money_flow_20, ob_imbalance
    The real TSE "قدرت خریدار به فروشنده" and "ورود/خروج پول حقیقی" are computed
    by the exchange from per-tick buy/sell flags and buyer/seller counts. Our
    source has no tick-level direction, so these are reconstructed from the close
    location value and signed volume. They are CORRELATES, not the exchange
    figures, and must not be reported as the official TSE metrics.

NOT AVAILABLE AT ALL (and therefore NOT fabricated):
    order-book depth, bid/ask spread book, limit-queue / iceberg detection,
    true buyer-vs-seller trade counts.

Usage:
    python src/data_processing/phase8_dataset.py [--with-news] [--out ...]
"""

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in ("src/models", "src/data_processing"):
    if str(REPO_ROOT / _p) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / _p))

import baseline_stock_only as base  # noqa: E402

logger = logging.getLogger("phase8_dataset")

TRAIN_END = pd.Timestamp("2024-06-30")
VALID_END = pd.Timestamp("2024-12-31")
TEST_START = pd.Timestamp("2025-01-01")
TEST_END = pd.Timestamp("2025-12-31")   # calendar 2025 only - never leak into 2026

DEFAULT_SRC = REPO_ROOT / "final_5min"
DEFAULT_MERGED = REPO_ROOT / "merged_stock_news_5m.parquet"
DEFAULT_OUT = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"
DEFAULT_STATS = REPO_ROOT / ".cache" / "phase8" / "dataset_stats.json"

MICRO_FEATURES = [
    "vol_ratio_30", "trade_size_avg", "close_location", "hl_range_pct",
    "mfi_14", "cmf_20", "buyer_power_ratio", "net_money_flow_20",
    "ob_imbalance", "amihud_illiq_20", "corwin_schultz_spread",
]
PROXY_FEATURES = {"buyer_power_ratio", "net_money_flow_20", "ob_imbalance"}

# ---------------------------------------------------------------------------
# Daily resampling from the 5-minute candle store
# ---------------------------------------------------------------------------
def load_5m(src: Path) -> pd.DataFrame:
    """Read every ticker parquet into one 5-minute frame."""
    import duckdb
    con = duckdb.connect()
    pat = str(src / "*.parquet").replace("\\", "/")
    df = con.execute(f"""
        SELECT Symbol, CAST(DateTime AS TIMESTAMP) AS DateTime,
               CAST(Open AS DOUBLE) AS Open, CAST(High AS DOUBLE) AS High,
               CAST(Low AS DOUBLE) AS Low,  CAST(Close AS DOUBLE) AS Close,
               CAST(Volume AS DOUBLE) AS Volume,
               CAST(TradeCount AS DOUBLE) AS TradeCount
        FROM read_parquet('{pat}', union_by_name = true)
        WHERE Close IS NOT NULL AND Close > 0
        ORDER BY Symbol, DateTime
    """).df()
    con.close()
    logger.info("Loaded 5m: %s rows | %d symbols | %s .. %s", f"{len(df):,}",
                df["Symbol"].nunique(), df["DateTime"].min(), df["DateTime"].max())
    return df


def to_daily(df5: pd.DataFrame) -> pd.DataFrame:
    """Fold 5-minute candles into calendar-day OHLCV bars per symbol."""
    d = df5.copy()
    d["Date"] = pd.to_datetime(d["DateTime"]).dt.normalize()
    g = (d.groupby(["Symbol", "Date"], observed=True)
           .agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"),
                Close=("Close", "last"), Volume=("Volume", "sum"),
                TradeCount=("TradeCount", "sum"))
           .reset_index())
    g["DateTime"] = g["Date"]
    logger.info("Daily bars: %s rows | %d sessions | %s .. %s", f"{len(g):,}",
                g["Date"].nunique(), g["Date"].min(), g["Date"].max())
    return g.drop(columns=["Date"])


# ---------------------------------------------------------------------------
# TSE microstructure features
# ---------------------------------------------------------------------------
def _corwin_schultz(high, low, close, win=2):
    """Corwin-Schultz (2012) two-day high-low spread estimator, in percent.

    A microstructure friction proxy derived from the bid-ask spread using only
    highs, lows and closes (we have no order book).
    """
    h, l = pd.Series(high), pd.Series(low)
    b = np.log(h / l).pow(2)
    gamma = b.rolling(win).sum() - b.shift(1).pow(2)
    k = 3 - 2 * np.sqrt(2.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        alpha = (np.sqrt(2 * b) - np.sqrt(b)) / k - np.sqrt(np.maximum(gamma, 0.0) / k)
        s = 2 * (np.exp(alpha) - 1.0) / (1.0 + np.exp(alpha))
    return (s * 100.0).replace([np.inf, -np.inf], np.nan).clip(0, 50)


def add_microstructure(day: pd.DataFrame) -> pd.DataFrame:
    """Attach TSE microstructure features (real + clearly-labelled proxies)."""
    out = []
    for _, g in day.groupby("Symbol", sort=False):
        g = g.sort_values("DateTime").copy()
        o, h, l, c, v, tc = (g["Open"].astype(float), g["High"].astype(float),
                             g["Low"].astype(float), g["Close"].astype(float),
                             g["Volume"].astype(float), g["TradeCount"].astype(float))

        rng = (h - l).replace(0.0, np.nan)

        # --- REAL microstructure ---
        g["hl_range_pct"] = 100.0 * rng / c
        g["close_location"] = (((c - l) - (h - c)) / rng).clip(-1, 1).fillna(0.0)
        g["vol_ratio_30"] = v / v.rolling(30, min_periods=10).mean().replace(0, np.nan)
        g["trade_size_avg"] = np.divide(v, tc.replace(0, np.nan))
        tp = (h + l + c) / 3.0
        raw_mf = tp * v
        pos_mf = raw_mf.where(tp.diff() > 0, 0.0)
        neg_mf = raw_mf.where(tp.diff() < 0, 0.0)
        pos_sum = pos_mf.rolling(14, min_periods=7).sum()
        neg_sum = neg_mf.rolling(14, min_periods=7).sum()
        mfr = pos_sum / (neg_sum.replace(0, np.nan))
        g["mfi_14"] = (100.0 - 100.0 / (1.0 + mfr)).clip(0, 100)
        mf_ratio = raw_mf.rolling(20, min_periods=10).sum() / \
            v.rolling(20, min_periods=10).sum().replace(0, np.nan)
        g["cmf_20"] = mf_ratio
        dv = (c * v)
        g["amihud_illiq_20"] = (
            (c.pct_change().abs() / dv.replace(0, np.nan))
            .rolling(20, min_periods=10).mean())
        g["corwin_schultz_spread"] = _corwin_schultz(h, l, c)

        # --- PROXY metrics (no tick-level buy/sell flags in our source) ---
        g["ob_imbalance"] = ((c - o) / rng).clip(-1, 1).fillna(0.0)
        # buyer power ~ share of money flow on up-ticks, rescaled to [0, 2]
        g["buyer_power_ratio"] = ((mfr / (1.0 + mfr)) * 2.0).clip(0, 2)
        # net "real" money flow: signed volume, normalised to [-1, 1]
        g["net_money_flow_20"] = (mf_ratio * g["close_location"]).clip(-1, 1)
        out.append(g)

    res = pd.concat(out, ignore_index=True)
    res[MICRO_FEATURES] = (res[MICRO_FEATURES]
                           .replace([np.inf, -np.inf], np.nan))
    return res.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)

def attach_news(day: pd.DataFrame, merged: Path) -> pd.DataFrame:
    """LEFT-JOIN daily-rolled news sentiment (2025 coverage only).

    The merged 5m news file only spans 2025, so this creates a train/test
    asymmetry by construction. Use only for the ablation.
    """
    import duckdb
    con = duckdb.connect()
    pat = str(merged).replace("\\", "/")
    q = f"""
        SELECT CAST(ts AS DATE) AS Date,
               symbol AS Symbol,
               AVG(news_sentiment_mean)  AS news_sentiment_mean,
               AVG(news_sentiment_std)   AS news_sentiment_std,
               AVG(news_positive_ratio)  AS news_positive_ratio,
               AVG(news_negative_ratio)  AS news_negative_ratio,
               SUM(news_article_count)   AS news_article_count,
               MIN(minutes_since_news)   AS minutes_since_news
        FROM read_parquet('{pat}', union_by_name = true)
        GROUP BY 1, 2
    """
    nd = con.execute(q).df()
    con.close()
    merged_out = day.merge(nd, on=["Date", "Symbol"], how="left")
    n_cov = int(merged_out["news_sentiment_mean"].notna().sum())
    logger.warning("news joined on %d/%d rows (%.1f%%) - news exists ONLY for 2025",
                   n_cov, len(merged_out), 100.0 * n_cov / max(len(merged_out), 1))
    return merged_out


def split_frame(feat: pd.DataFrame):
    """Chronological TRAIN / VALID / TEST masks. TEST is 2025 and never tuned on."""
    tr = feat[feat["DateTime"] <= TRAIN_END]
    va = feat[(feat["DateTime"] > TRAIN_END) & (feat["DateTime"] <= VALID_END)]
    te = feat[(feat["DateTime"] >= TEST_START) & (feat["DateTime"] <= TEST_END)]
    dropped = int((feat["DateTime"] > TEST_END).sum())
    if dropped:
        logger.warning("dropped %d rows after %s (post-2025 data kept out of TEST)",
                       dropped, TEST_END.date())
    return tr, va, te


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Phase 8 multi-year daily dataset.")
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--merged", default=str(DEFAULT_MERGED))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--stats", default=str(DEFAULT_STATS))
    ap.add_argument("--with-news", action="store_true",
                    help="join 2025-only news sentiment (train/test mismatch)")
    ap.add_argument("--no-flat-filter", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    t0 = time.time()
    df5 = load_5m(Path(args.src))
    day = to_daily(df5)
    day = add_microstructure(day)

    if args.with_news:
        day = attach_news(day, Path(args.merged))

    feat = base.compute_technical_indicators_per_symbol(day)
    n_raw = len(feat)
    if not args.no_flat_filter:
        feat = feat[feat["target_return"].abs() > 1e-12]
    feat = feat.replace([np.inf, -np.inf], np.nan)
    feat = feat.dropna(subset=MICRO_FEATURES).reset_index(drop=True)
    feat = feat.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)

    tr, va, te = split_frame(feat)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    feat.to_parquet(out, index=False)

    def blk(d, label):
        return {"split": label, "rows": int(len(d)),
                "sessions": int(d["DateTime"].nunique()) if len(d) else 0,
                "symbols": int(d["Symbol"].nunique()) if len(d) else 0,
                "from": str(d["DateTime"].min()) if len(d) else None,
                "to": str(d["DateTime"].max()) if len(d) else None}

    stats = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source_5m": str(args.src), "output": str(out),
        "rows_5m": int(len(df5)), "rows_daily_raw": int(n_raw),
        "rows_daily_final": int(len(feat)),
        "flat_filter": not args.no_flat_filter,
        "news_joined": bool(args.with_news),
        "microstructure_features": MICRO_FEATURES,
        "proxy_features": sorted(PROXY_FEATURES),
        "unavailable": ["order_book_depth", "limit_queue", "true_buyer_seller_counts"],
        "splits": [blk(tr, "train"), blk(va, "valid"), blk(te, "test_2025")],
        "test_positive_rate": round(float((te["target_direction"] > 0.5).mean()), 4) if len(te) else None,
        "elapsed_seconds": round(time.time() - t0, 1),
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    print("\n" + "=" * 92)
    print("  PHASE 8 - MULTI-YEAR DAILY DATASET WITH TSE MICROSTRUCTURE")
    print("=" * 92)
    print(f"  5-minute rows          : {stats['rows_5m']:,}")
    print(f"  Daily rows (final)     : {len(feat):,}  (pre-filter {n_raw:,})")
    print(f"  Microstructure feats   : {len(MICRO_FEATURES)} "
          f"({len(PROXY_FEATURES)} labelled PROXY: {sorted(PROXY_FEATURES)})")
    print(f"  News joined            : {args.with_news}")
    for b in stats["splits"]:
        print(f"  {b['split']:>10s} : {b['rows']:>8,} rows | {b['sessions']:>4} sessions | "
              f"{b['symbols']:>2} syms | {b['from']} .. {b['to']}")
    print(f"  Test up-share          : {stats['test_positive_rate']}")
    print(f"  Output                 : {out}")
    print("=" * 92 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())