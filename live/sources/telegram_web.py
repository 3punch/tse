"""Telegram ingestion without an api_id.

`my.telegram.org` rate-limits app creation ("Too many attempts"), which blocks
Telethon entirely. But public channels have a web preview at `t.me/s/<channel>`
that needs no credentials, and it carries the same posts.

Verified 2026-10-27 on `tsepress`: 20 posts, `data-post` ids, ISO-8601
timestamps, and live market content from that morning — "بخش عمده صف فروش
#شپنا رو خریدند", "#فخوز به صف خرید نشست". That is exactly the order-book
commentary the event layer wants.

An earlier attempt at this endpoint failed with `SSL: UNEXPECTED_EOF_WHILE_READING`
on 2026-10-25. The network was the problem, not the endpoint — it works now. So
this module retries, and falls back to an RSSHub mirror which renders the same
channel as RSS.

Limitations, stated plainly:
  * Only the ~20 most recent posts per fetch. History is not paginated here.
  * Public channels only. Private/invite-only channels have no preview.
  * It is HTML scraping, so a Telegram redesign breaks it. The RSSHub fallback
    exists for that reason.

    python -m live.sources.telegram_web --check
    python -m live.sources.telegram_web --fetch
    python -m live.sources.telegram_web --fetch --channels tsepress twitter_bourse
"""

from __future__ import annotations

import argparse
import hashlib
import html
import re
import time

import requests

from live import db

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"),
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

# Same split as the research corpus: two market channels, the rest general.
CHANNELS = {
    "market": ["tsepress", "twitter_bourse"],
    "general": ["akhbarefori", "Mehrnews", "khabaronline_ir", "Farsna",
                "tasnimnews", "entekhab_ir"],
}

RSSHUB_MIRRORS = [
    "https://rsshub.rssforever.com/telegram/channel/{ch}",
    "https://rsshub.app/telegram/channel/{ch}",
]

_TEXT = re.compile(
    r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>\s*(?:<div class="tgme_widget_message_'
    r'footer|</div>)', re.S)
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"')
_POST = re.compile(r'data-post="([^"/]+)/(\d+)"')


def _clean(fragment: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", fragment)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


def parse_web(html_text: str, channel: str) -> list[dict]:
    """Split the preview page into messages. Newest last, as Telegram renders it."""
    out = []
    # Each message lives in a wrapper; splitting there keeps id, time and text
    # aligned. Parsing the three patterns globally would misalign them.
    chunks = html_text.split("tgme_widget_message_wrap")[1:]
    for ch in chunks:
        post = _POST.search(ch)
        if not post:
            continue
        pid = post.group(2)
        tm = _TIME.search(ch)
        txt = _TEXT.search(ch)
        text = _clean(txt.group(1)) if txt else ""
        if not text:
            continue
        out.append({
            "channel": channel,
            "message_id": f"{channel}/{pid}",
            "posted_at": tm.group(1) if tm else None,
            "text": text[:1200],
        })
    return out


def fetch_web(channel: str, retries: int = 3) -> list[dict]:
    last = None
    for attempt in range(retries):
        try:
            r = requests.get(f"https://t.me/s/{channel}", headers=HEADERS, timeout=25)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            return parse_web(r.text, channel)
        except Exception as e:                                    # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"{channel}: {type(last).__name__}: {last}")


def fetch_rsshub(channel: str) -> list[dict]:
    """Fallback: an RSSHub mirror renders the channel as RSS."""
    for tpl in RSSHUB_MIRRORS:
        try:
            r = requests.get(tpl.format(ch=channel), headers=HEADERS, timeout=25)
            if r.status_code != 200 or "<item" not in r.text:
                continue
            out = []
            for block in re.findall(r"<item[^>]*>(.*?)</item>", r.text, re.S):
                title = re.search(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>",
                                  block, re.S)
                link = re.search(r"<link[^>]*>(.*?)</link>", block, re.S)
                date = re.search(r"<pubDate[^>]*>(.*?)</pubDate>", block, re.S)
                text = _clean(title.group(1)) if title else ""
                if not text:
                    continue
                key = (link.group(1) if link else text).strip()
                out.append({
                    "channel": channel,
                    "message_id": f"{channel}/{hashlib.sha1(key.encode()).hexdigest()[:16]}",
                    "posted_at": date.group(1).strip() if date else None,
                    "text": text[:1200],
                })
            if out:
                return out
        except Exception:                                         # noqa: BLE001
            continue
    return []


def fetch(channels: list[str] | None = None, verbose: bool = True) -> int:
    db.init()
    channels = channels or CHANNELS["market"] + CHANNELS["general"]
    total = 0
    for ch in channels:
        rows, source = [], "web"
        try:
            rows = fetch_web(ch)
        except Exception as e:                                    # noqa: BLE001
            if verbose:
                print(f"  {ch:18s} web failed ({type(e).__name__}), trying RSSHub")
            rows = fetch_rsshub(ch)
            source = "rsshub"
        if not rows:
            if verbose:
                print(f"  {ch:18s} 0 messages")
            continue
        payload = [(r["channel"], r["message_id"], r["posted_at"], r["text"], None)
                   for r in rows]
        with db.session() as con:
            before = con.total_changes
            con.executemany(
                "INSERT OR IGNORE INTO news_raw "
                "(channel,message_id,posted_at,text,views) VALUES (?,?,?,?,?)", payload)
            new = con.total_changes - before
        total += new
        if verbose:
            print(f"  {ch:18s} {len(rows):3d} posts, {new:3d} new  ({source})")
    return total


def check() -> None:
    db.init()
    print("channel reachability (t.me/s preview)")
    for group, chans in CHANNELS.items():
        for ch in chans:
            try:
                rows = fetch_web(ch)
                latest = max((r["posted_at"] or "" for r in rows), default="")
                print(f"  {ch:18s} {group:8s} {len(rows):3d} posts  latest {latest[:16]}")
            except Exception as e:                                # noqa: BLE001
                print(f"  {ch:18s} {group:8s} FAIL {type(e).__name__}")
    with db.connect() as con:
        n = con.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
        print(f"\n  news_raw rows: {n}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Telegram via public web preview")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--channels", nargs="*")
    ap.add_argument("--market-only", action="store_true")
    args = ap.parse_args()
    if args.check:
        check()
    elif args.fetch:
        chans = args.channels or (CHANNELS["market"] if args.market_only
                                  else CHANNELS["market"] + CHANNELS["general"])
        n = fetch(chans)
        print(f"\n{n} new rows in news_raw")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
