"""News ingestion over RSS — the working alternative to Telegram.

Context: my.telegram.org is rate-limiting this account ("Too many attempts"), so
Telethon cannot be authorised. But the 33 Telegram channels the research corpus
came from are news *agencies*, and agencies publish RSS. Same editorial content,
no phone number, no api_id, no rate limit, and structured XML instead of scraped
HTML.

Two of these feeds are better than the Telegram channels they replace:

  sena.ir          پایگاه خبری بازار سرمایه ایران — the official capital-market
                   news agency. The closest thing to a market-specific wire.
  donya-e-eqtesad  Iran's main business daily.

Verified live 2026-10-26: Mehrnews economy (30 items), Donya-e-Eqtesad (30),
SENA (30), IRNA, ISNA, Khabaronline, Mehrnews general. Fars and Tasnim time out
from this network; they are listed as disabled so the failure is visible rather
than silent.

    python -m live.sources.rss --check
    python -m live.sources.rss --fetch
    python -m live.sources.rss --fetch --market-only
"""

from __future__ import annotations

import argparse
import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests

from live import db

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# category: market = directly about the exchange, economy = macro/business,
# general = broad news that occasionally carries market-relevant items.
FEEDS: list[dict] = [
    {"name": "sena", "url": "https://sena.ir/rss", "category": "market", "enabled": True},
    {"name": "donya_eqtesad", "url": "https://donya-e-eqtesad.com/fa/rss",
     "category": "market", "enabled": True},
    {"name": "mehr_economy", "url": "https://www.mehrnews.com/rss/tp/66",
     "category": "economy", "enabled": True},
    {"name": "khabaronline", "url": "https://www.khabaronline.ir/rss",
     "category": "economy", "enabled": True},
    {"name": "irna", "url": "https://www.irna.ir/rss", "category": "general", "enabled": True},
    {"name": "isna", "url": "https://www.isna.ir/rss", "category": "general", "enabled": True},
    {"name": "mehrnews", "url": "https://www.mehrnews.com/rss",
     "category": "general", "enabled": True},
    {"name": "entekhab", "url": "https://www.entekhab.ir/fa/rss",
     "category": "general", "enabled": True},
    # Verified unreachable from this network on 2026-10-26. Kept for visibility.
    {"name": "farsnews", "url": "https://www.farsnews.ir/rss",
     "category": "general", "enabled": False},
    {"name": "tasnim", "url": "https://www.tasnimnews.com/fa/rss/1/0/1/0",
     "category": "general", "enabled": False},
]

_TAG = re.compile(r"\{.*?\}")


def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    return re.sub(r"\s+", " ", s).strip()


def _parse(xml_text: str) -> list[dict]:
    """Tolerant RSS 2.0 / Atom parser. Namespaces are stripped, not honoured."""
    try:
        root = ET.fromstring(xml_text.encode("utf-8", "ignore"))
    except ET.ParseError:
        return []

    items = []
    for el in root.iter():
        tag = _TAG.sub("", el.tag).lower()
        if tag not in ("item", "entry"):
            continue
        rec = {"title": "", "body": "", "link": "", "guid": "", "published": ""}
        for child in el:
            ct = _TAG.sub("", child.tag).lower()
            val = (child.text or "").strip()
            if ct == "title":
                rec["title"] = _clean(val)
            elif ct in ("description", "summary", "content"):
                if len(_clean(val)) > len(rec["body"]):
                    rec["body"] = _clean(val)
            elif ct == "link":
                rec["link"] = val or child.attrib.get("href", "")
            elif ct in ("guid", "id"):
                rec["guid"] = val
            elif ct in ("pubdate", "published", "updated", "date"):
                rec["published"] = val
        text = f"{rec['title']}. {rec['body']}".strip(". ")
        if not text:
            continue
        key = rec["guid"] or rec["link"] or hashlib.sha1(
            text.encode("utf-8")).hexdigest()
        rec["message_id"] = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
        rec["text"] = text[:1200]
        items.append(rec)
    return items


def _iso(published: str) -> str | None:
    if not published:
        return None
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(published.strip(), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    return None


def fetch(feeds: list[dict] | None = None, verbose: bool = True) -> int:
    db.init()
    feeds = feeds or [f for f in FEEDS if f["enabled"]]
    total = 0
    for f in feeds:
        try:
            r = requests.get(f["url"], headers=HEADERS, timeout=20)
            if r.status_code != 200:
                if verbose:
                    print(f"  {f['name']:16s} HTTP {r.status_code}")
                continue
            items = _parse(r.text)
            rows = [(f["name"], it["message_id"], _iso(it["published"]),
                     it["text"], None) for it in items]
            if rows:
                with db.session() as con:
                    before = con.total_changes
                    con.executemany(
                        "INSERT OR IGNORE INTO news_raw "
                        "(channel,message_id,posted_at,text,views) VALUES (?,?,?,?,?)",
                        rows)
                    new = con.total_changes - before
                total += new
                if verbose:
                    print(f"  {f['name']:16s} {len(items):3d} items, {new:3d} new")
            elif verbose:
                print(f"  {f['name']:16s} 0 items parsed")
        except Exception as e:                                    # noqa: BLE001
            if verbose:
                print(f"  {f['name']:16s} FAIL {type(e).__name__}: {str(e)[:44]}")
    return total


def check() -> None:
    db.init()
    print("feed reachability")
    for f in FEEDS:
        flag = "" if f["enabled"] else "  (disabled)"
        try:
            r = requests.get(f["url"], headers=HEADERS, timeout=12)
            n = len(_parse(r.text)) if r.status_code == 200 else 0
            print(f"  {f['name']:16s} {f['category']:8s} {r.status_code} items={n:3d}{flag}")
        except Exception as e:                                    # noqa: BLE001
            print(f"  {f['name']:16s} {f['category']:8s} FAIL {type(e).__name__}{flag}")
    with db.connect() as con:
        print(f"\n  news_raw rows: {con.execute('SELECT COUNT(*) FROM news_raw').fetchone()[0]}")


def main() -> None:
    ap = argparse.ArgumentParser(description="RSS news ingestion")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--market-only", action="store_true")
    args = ap.parse_args()
    if args.check:
        check()
    elif args.fetch:
        feeds = [f for f in FEEDS if f["enabled"]
                 and (not args.market_only or f["category"] == "market")]
        n = fetch(feeds)
        print(f"\n{n} new rows in news_raw")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
