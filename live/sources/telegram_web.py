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
import logging

log = logging.getLogger(__name__)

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
                # RSSHub pubDate is RFC-822 while parse_web() emits ISO-8601.
                # Storing the raw string put 45 mixed-format timestamps into
                # news_raw on 2026-11-24, which silently broke MAX()/ORDER BY
                # posted_at. Normalise at write time; existing rows are left
                # untouched (no backfill in this phase).
                from live.sources.rss import _iso
                posted = _iso(date.group(1).strip()) if date else None
                out.append({
                    "channel": channel,
                    "message_id": f"{channel}/{hashlib.sha1(key.encode()).hexdigest()[:16]}",
                    "posted_at": posted,
                    "text": text[:1200],
                })
            if out:
                return out
        except Exception:                                         # noqa: BLE001
            continue
    return []


# Per-source outcome vocabulary, shared with the engine. `failed` means the
# channel could not be read by either path; `empty` means both paths answered
# but had nothing to say. Conflating those two is what made a broken scraper
# look like a quiet channel.
STATUS_OK = "ok"
STATUS_EMPTY = "empty"
STATUS_FAILED = "failed"

SUCCESS_STATUSES = (STATUS_OK, STATUS_EMPTY)


def fetch_detailed(channels: list[str] | None = None,
                   verbose: bool = True) -> dict:
    """Collect every channel and report which path produced the messages.

    An HTTP 200 whose HTML no longer matches the widget markup parses to an
    empty list, which used to be indistinguishable from a quiet channel and
    never triggered the RSSHub mirror. An empty primary result is now treated
    as a soft failure and the fallback runs; only when both paths come back
    empty *and* the primary raised do we call the channel failed.
    """
    db.init()
    channels = channels or CHANNELS["market"] + CHANNELS["general"]
    total = 0
    sources: list[dict] = []
    for ch in channels:
        rec = {"name": ch, "kind": "telegram_web", "status": STATUS_OK,
               "items": 0, "new": 0, "error": None, "path": None,
               "fallback_reason": None}
        rows: list[dict] = []
        primary_error = None
        try:
            rows = fetch_web(ch)
        except Exception as e:                                    # noqa: BLE001
            primary_error = f"{type(e).__name__}: {str(e)[:60]}"

        if rows:
            rec["path"] = "web"
        else:
            # Soft failure: either the request raised, or it succeeded but we
            # could not recognise a single message in the response.
            rec["path"] = "rsshub"
            rec["fallback_reason"] = (
                f"primary failed ({primary_error})" if primary_error
                else "primary returned no usable messages")
            rows = fetch_rsshub(ch)
            if not rows:
                rec["status"] = STATUS_FAILED if primary_error else STATUS_EMPTY
                rec["error"] = (primary_error or
                                "no messages from web preview or RSSHub")

        if rows:
            rec["items"] = len(rows)
            payload = [(r["channel"], r["message_id"], r["posted_at"],
                        r["text"], None) for r in rows]
            with db.session() as con:
                before = con.total_changes
                con.executemany(
                    "INSERT OR IGNORE INTO news_raw "
                    "(channel,message_id,posted_at,text,views)"
                    " VALUES (?,?,?,?,?)", payload)
                new = con.total_changes - before
            rec["new"] = new
            total += new
        sources.append(rec)
        if verbose:
            if rec["status"] in SUCCESS_STATUSES:
                extra = (f"  ({rec['path']})" if rec["path"] == "rsshub"
                         else "")
                log.info(f"  {ch:18s} {rec['items']:3d} posts,"
                      f" {rec['new']:3d} new{extra}")
            else:
                log.warning(f"  {ch:18s} FAIL {rec['status']}:"
                      f" {str(rec['error'])[:50]}")
    return {"new": total, "sources": sources}


def fetch(channels: list[str] | None = None, verbose: bool = True) -> int:
    """Backward-compatible wrapper: number of newly stored rows."""
    return fetch_detailed(channels, verbose)["new"]


def check() -> None:
    db.init()
    log.info("channel reachability (t.me/s preview)")
    for group, chans in CHANNELS.items():
        for ch in chans:
            try:
                rows = fetch_web(ch)
                latest = max((r["posted_at"] or "" for r in rows), default="")
                log.info(f"  {ch:18s} {group:8s} {len(rows):3d} posts  latest {latest[:16]}")
            except Exception as e:                                # noqa: BLE001
                log.warning(f"  {ch:18s} {group:8s} FAIL {type(e).__name__}")
    with db.connect() as con:
        n = con.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
        log.info(f"\n  news_raw rows: {n}")


def main() -> None:
    from live.logging_setup import configure as _logcfg
    _logcfg()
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
