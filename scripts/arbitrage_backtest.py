"""CLI: no-lookahead gold-relative arbitrage backtest.

Examples:
    python scripts/arbitrage_backtest.py
    python scripts/arbitrage_backtest.py --kind ime --fund ime_fund_ayar
    python scripts/arbitrage_backtest.py --z 2 --horizon 10 --cost 2.5 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import arbitrage_backtest as B  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="بک تست آربیتراژ طلا (پروکسی)")
    ap.add_argument("--kind", choices=["etf", "ime"], default="etf")
    ap.add_argument("--symbol", default="عیار", help="نماد ETF در final_5min")
    ap.add_argument("--fund", default="ime_fund_ayar", help="شناسهٔ صندوق IME")
    ap.add_argument("--z", type=float, default=2.0, help="آستانهٔ z منفی")
    ap.add_argument("--horizon", type=int, default=10)
    ap.add_argument("--cost", type=float, default=2.5, help="هزینهٔ رفت وبرگشت ٪")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default="", help="نوشتن JSON در این مسیر")
    a = ap.parse_args(argv)

    series = B.build_series(kind=a.kind, symbol=a.symbol, fund=a.fund)
    result = B.run_backtest(series, entry_z=a.z, horizon=a.horizon,
                            cost_pct=a.cost)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(payload, encoding="utf-8")
    if a.json:
        print(payload)
        return 0

    s = result["summary"]
    print(f"معامله ها: {s['trades']} · بازه: {s['first_entry']} .. {s['last_exit']}")
    print(f"ناخالص: {s['gross_mean_pct']:.2f}% · خالص: {s['net_mean_pct']:.2f}% "
          f"· میانه: {s['median_net_pct']:.2f}% · برد: {s['hit_rate_pct']:.0f}%")
    print(f"t: {s['t_stat']} · حکم: {s['verdict']}")
    print(result["note"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
