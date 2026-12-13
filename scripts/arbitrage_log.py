"""CLI: scan once and append the result to the signal log.

Examples:
    python scripts/arbitrage_log.py
    python scripts/arbitrage_log.py --json
    python scripts/arbitrage_log.py --scan-path runtime_config/arbitrage_input.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import arbitrage, arbitrage_log  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ثبت سیگنال آربیتراژ در JSONL")
    ap.add_argument("--scan-path", default="", help="مسیر اسنپ شات ورودی")
    ap.add_argument("--log-path", default="", help="مسیر فایل JSONL")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    result = arbitrage.scan(a.scan_path or None)
    rec = arbitrage_log.append(result, a.log_path or None)
    payload = {"scan": result, "log": rec}
    if a.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"ready={result['ready']} · screened={result['summary']['screened']} "
              f"· opportunities={result['summary']['opportunities']}")
        print(f"appended={rec['appended']} · {rec['path']}")
        for x in result["items"]:
            if x["opportunity"]:
                print(f"  {x['strategy']} · {x['instrument']} · "
                      f"gap={x['gap_percent']}% · net={x['net_profit_percent']}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
