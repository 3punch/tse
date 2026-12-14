"""CLI for the optional, exploratory vectorbt scanner.

Never imported by the web app or paper engine. Install research extras first:

    pip install -r requirements-research.txt

Example:

    python scripts/vectorbt_scan.py \
      --config configs/vectorbt_scan.example.json \
      --output reports/vectorbt_scan.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from research.vectorbt_scan import (
    GOLD_PATH,
    LABEL,
    PANEL_PATH,
    ScanConfig,
    load_gold,
    load_panel,
    make_report,
    walk_forward,
    write_report,
)


def _load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("config must be a JSON object")
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description="EXPLORATORY vectorbt parameter scan")
    ap.add_argument("--config", type=Path, help="JSON config with ScanConfig fields")
    ap.add_argument("--panel", type=Path, default=PANEL_PATH)
    ap.add_argument("--gold", type=Path, default=GOLD_PATH)
    ap.add_argument("--output", type=Path,
                    default=ROOT / "reports" / "vectorbt_scan.json")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--train-end")
    ap.add_argument("--test-start")
    ap.add_argument("--as-of")
    ap.add_argument("--walk-forward", action="store_true",
                    help="add expanding-window walk-forward diagnostics")
    ap.add_argument("--fold-years", type=int, default=1)
    args = ap.parse_args()

    raw = _load_config(args.config)
    for key, value in (("seed", args.seed), ("train_end", args.train_end),
                       ("test_start", args.test_start)):
        if value is not None:
            raw[key] = value
    cfg = ScanConfig(**raw)
    try:
        close, open_ = load_panel(args.panel)
        gold = load_gold(args.gold)
        report = make_report(close, open_, gold, cfg, panel_path=args.panel,
                             gold_path=args.gold, as_of=args.as_of)
        if args.walk_forward:
            report["walk_forward"] = walk_forward(
                close, open_, gold, cfg, fold_years=args.fold_years)
        write_report(report, args.output)
    except RuntimeError as exc:
        # The research extra is optional. Do not show a traceback for the
        # expected case where it is not installed.
        print(str(exc), file=sys.stderr)
        return 2
    best = report["scan"]["best"]
    print(f"{LABEL}: {args.output}")
    print(f"best={json.dumps(best, ensure_ascii=False, sort_keys=True)}")
    print(f"holdout={report['holdout']['status']}")
    print(f"report_sha256={report['report_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
