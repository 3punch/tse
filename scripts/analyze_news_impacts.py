"""Write per-headline, per-symbol impact reasons and analysis.

Examples:
    python scripts/analyze_news_impacts.py --status
    python scripts/analyze_news_impacts.py --limit 4 --batch-size 4 --verbose
    python scripts/analyze_news_impacts.py --all --force --batch-size 6
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import news_impact as NI  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="تحلیل اثر تک خبر بر تک نماد")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--all", action="store_true",
                    help="همهٔ خبرها، نه فقط خبرهای پیوندخورده")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--db-path", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args(argv)

    result = (NI.status(db_path=a.db_path or None) if a.status else
              NI.analyze(limit=a.limit or None, batch_size=a.batch_size,
                         force=a.force, only_linked=not a.all,
                         db_path=a.db_path or None, verbose=a.verbose))
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
