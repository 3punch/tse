"""
bundle_precheck.py
------------------
Baseline pre-processing check for the merged stock+news dataset.

Rebuilds the feature frame from merged_stock_news_5m.parquet, applies the same
chronological split used by train_hf_tabular.py and (re)writes the feature bundle
consumed by every training worker -- WITHOUT spawning any model worker.

Reports row counts, time span, ticker coverage and news coverage so the dataset
size can be validated before launching a full training run.

Usage:
    python src/models/bundle_precheck.py
"""

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

import train_hf_tabular as th  # noqa: E402  (needs MODELS_DIR on sys.path first)

try:  # make Persian tickers printable on legacy Windows consoles
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("bundle_precheck")

EXPECTED_MIN_ROWS = 20000


def run_precheck(merged_path: str = th.DEFAULT_MERGED,
                 outdir: str = th.DEFAULT_OUTDIR) -> Dict[str, Any]:
    """Feature engineering -> chronological split -> bundle. Returns the summary."""
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)

    logger.info("Building feature frame from %s", merged_path)
    feat = th.build_feature_frame(merged_path)
    tr_i, va_i, te_i = th.chronological_split(len(feat))
    bundle = th.dump_bundle(out, feat, th.COMBINED_COLS, tr_i, va_i, te_i)
    meta = th.read_json(out / "bundle.json")

    feat_sorted = feat.sort_values("DateTime").reset_index(drop=True)
    news_mask = feat_sorted["minutes_since_news"] < 10 ** 6
    y_clf = feat_sorted["target_direction"].to_numpy(dtype=float)[te_i]

    summary: Dict[str, Any] = {
        "merged_path": str(merged_path),
        "bundle_path": str(bundle),
        "rows_total": int(len(feat_sorted)),
        "train_n": meta["train_n"],
        "valid_n": meta["valid_n"],
        "test_n": meta["test_n"],
        "min_ts": str(feat_sorted["DateTime"].min()),
        "max_ts": str(feat_sorted["DateTime"].max()),
        "n_symbols": int(feat_sorted["Symbol"].nunique()),
        "symbols": sorted(str(s) for s in feat_sorted["Symbol"].unique()),
        "rows_with_news": int(news_mask.sum()),
        "news_rows_ratio": round(float(news_mask.mean()), 4),
        "test_positive_rate": round(float(np.mean(y_clf)), 4) if len(y_clf) else None,
        "feature_cols": list(th.COMBINED_COLS),
        "meets_20k_target": bool(len(feat_sorted) >= EXPECTED_MIN_ROWS),
    }

    print("\n" + "=" * 78)
    print("  BASELINE PRE-PROCESSING CHECK (features -> split -> bundle)")
    print("=" * 78)
    print(f"  Merged input          : {summary['merged_path']}")
    print(f"  Feature bundle        : {summary['bundle_path']}")
    print(f"  TOTAL TRAINING ROWS   : {summary['rows_total']:,} "
          f"({'OK >= 20,000' if summary['meets_20k_target'] else 'BELOW 20,000 TARGET'})")
    print(f"  Chronological split   : train={summary['train_n']:,} | "
          f"valid={summary['valid_n']:,} | test={summary['test_n']:,}")
    print(f"  Time span             : {summary['min_ts']} .. {summary['max_ts']}")
    print(f"  Ticker coverage       : {summary['n_symbols']} symbols")
    print(f"  Symbols               : {', '.join(summary['symbols'])}")
    print(f"  Rows carrying news    : {summary['rows_with_news']:,} "
          f"({100 * summary['news_rows_ratio']:.1f}% of rows)")
    print(f"  Bundle columns        : {len(meta['columns'])} "
          f"({len(th.COMBINED_COLS)} features + DateTime + 2 targets)")
    print("=" * 78 + "\n")

    (out / "bundle_precheck.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    run_precheck(*(sys.argv[1:3] or ()))
