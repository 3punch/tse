"""Daily collector for IME gold funds — run this every day, forever.

Why: the fund premium mean-reverts with IC ≈ -0.5 and the round trip costs
0.23% (0.116% buy + 0.11875% sell), against a dealer's 1.5-3% on the physical
coin. That is a 6-10x cost advantage on the same trade, and the first structure
in this project where gross capture beats cost by more than 10x.

TGJU only keeps ~120 days for the newer funds, so history must be accumulated
locally from today. Appends one row per fund per day; never overwrites.

Output: fund_premium/ime_daily.csv   (date, fund, close, open, low, high)
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

import pandas as pd

OUT = Path("fund_premium/ime_daily.csv")
H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
LIST = "https://call1.tgju.org/ajax.json"
HIST = "https://api.tgju.org/v1/market/indicator/summary-table-data/"


def clean(x) -> float:
    s = re.sub(r"<[^>]+>", "", str(x)).replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return float("nan")


def funds() -> list[str]:
    """TGJU throttles aggressively; retry the list call with backoff."""
    last = None
    for attempt in range(5):
        try:
            cur = json.loads(urllib.request.urlopen(
                urllib.request.Request(LIST, headers=H), timeout=25).read())["current"]
            return sorted(k for k in cur if k.startswith("ime_fund_"))
        except Exception as e:                                # noqa: BLE001
            last = e
            print(f"  list retry {attempt + 1}/5 after {type(e).__name__}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"TGJU list endpoint unreachable: {last}")


def main() -> None:
    keys = funds()
    print(f"{len(keys)} IME funds")
    rows = []
    for k in keys:
        recs = None
        for attempt in range(3):
            try:
                d = json.loads(urllib.request.urlopen(
                    urllib.request.Request(HIST + k, headers=H), timeout=20).read())
                recs = d.get("data") or []
                break
            except Exception:                                 # noqa: BLE001
                time.sleep(2.0 * (attempt + 1))
        if not recs:
            print(f"  {k:26s} FAIL after retries")
            continue
        r = recs[0]                           # newest row
        rows.append({"date": pd.to_datetime(r[6], errors="coerce"),
                     "fund": k, "close": clean(r[3]), "open": clean(r[0]),
                     "low": clean(r[1]), "high": clean(r[2])})
        time.sleep(1.2)

    new = pd.DataFrame(rows).dropna(subset=["date"])
    if OUT.exists():
        old = pd.read_csv(OUT, parse_dates=["date"])
        new = pd.concat([old, new], ignore_index=True)
    new = new.drop_duplicates(subset=["date", "fund"], keep="last").sort_values(["date", "fund"])
    new.to_csv(OUT, index=False)
    print(f"\n{len(new):,} rows -> {OUT}")
    print(f"latest date {new.date.max().date()}, {new[new.date == new.date.max()].shape[0]} funds")


if __name__ == "__main__":
    main()
