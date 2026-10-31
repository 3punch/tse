"""Fetch English news about Iran markets from GDELT, month by month.

GDELT DOC API is free and historical: query + startdatetime/enddatetime.
It rate-limits aggressively (HTTP 429), so every request is spaced out and
retried with backoff.

Output: data/raw/news_en/gdelt_articles.parquet  (date, title, domain, query)
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

OUT = Path("data/raw/news_en")
OUT.mkdir(parents=True, exist_ok=True)
H = {"User-Agent": "Mozilla/5.0"}

QUERIES = [
    '"tehran stock exchange"',
    '"iran stock market"',
    '"iranian rial"',
    '"iran gold coin"',
]
START, END = "2025-01", "2025-12"


def months(start: str, end: str) -> list[tuple[str, str]]:
    s = pd.Period(start, freq="M")
    e = pd.Period(end, freq="M")
    out = []
    while s <= e:
        out.append((s.strftime("%Y%m%d") + "000000", (s + 1).strftime("%Y%m%d") + "000000"))
        s += 1
    return out


def get(url: str, tries: int = 4) -> dict | None:
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=H)
            return json.loads(urllib.request.urlopen(req, timeout=25).read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(8 * (k + 1))
                continue
            return None
        except Exception:                                     # noqa: BLE001
            time.sleep(3)
    return None


def main() -> None:
    rows, seen = [], set()
    for q in QUERIES:
        for i, (s, e) in enumerate(months(START, END)):
            url = ("http://api.gdeltproject.org/api/v2/doc/doc?query="
                   + urllib.parse.quote(q)
                   + "&mode=artlist&maxrecords=250&format=json&sort=datedesc"
                   + f"&startdatetime={s}&enddatetime={e}")
            d = get(url)
            n = 0
            for a in (d or {}).get("articles", []):
                u = a.get("url")
                if not u or u in seen:
                    continue
                seen.add(u)
                rows.append({
                    "date": pd.to_datetime(a.get("seendate", "")[:8], format="%Y%m%d",
                                           errors="coerce"),
                    "title": a.get("title", ""),
                    "domain": a.get("domain", ""),
                    "query": q,
                })
                n += 1
            print(f"{q:26s} {s[:6]} +{n:3d} (total {len(rows)})", flush=True)
            time.sleep(6)
    df = pd.DataFrame(rows).dropna(subset=["date"])
    df = df.drop_duplicates("title").sort_values("date")
    df.to_parquet(OUT / "gdelt_articles.parquet", index=False)
    print(f"\nwrote {len(df):,} articles  {df.date.min().date()} .. {df.date.max().date()}")


if __name__ == "__main__":
    main()
