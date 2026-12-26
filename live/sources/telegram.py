"""Telegram news ingestion via Telethon (MTProto).

Why Telethon and not the public web preview: `t.me/s/<channel>` was tested and
is unreliable from this network — `SSL: UNEXPECTED_EOF_WHILE_READING` and read
timeouts on three consecutive channels. MTProto through Telethon is the only
stable path, and it also gives message ids, edit history and channel metadata
that the HTML preview does not.

One manual step is unavoidable: Telegram requires an `api_id` / `api_hash` tied
to a phone number. Nobody can generate those on your behalf.

   1. Go to https://my.telegram.org  ->  API development tools
   2. Create an app (any name), copy the api_id and api_hash
   3. Put them in the environment, or in live/.telegram.json:
          {"api_id": 123456, "api_hash": "abcdef..."}
   4. First run asks for your phone number and the login code Telegram sends.
      The session is then cached in live/.telegram.session and never asks again.

Until then this module reports a clear error instead of failing silently, so the
rest of the platform can run without news.

    python -m live.sources.telegram --check
    python -m live.sources.telegram --fetch 50
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from live import db
import logging

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
SESSION = ROOT / ".telegram.session"
CREDS_FILE = ROOT / ".telegram.json"

# The 33 channels the research corpus came from, split by what they actually are.
# Only two of them are market-specific; the rest are general news agencies, which
# is why the earlier sentiment work failed — it was scoring war reporting.
CHANNELS = {
    "market": ["twitter_bourse", "tsepress"],
    "general": [
        "akhbarefori", "MyAsriran", "Mehrnews", "khabaronline_ir", "Khabar_Fouri",
        "IranIntlTV", "akharinkhabar", "VahidHeadline", "tasnimnews", "Farsna",
        "entekhab_ir", "Eslahatnews", "boltann", "bbcpersian", "dw_farsi",
        "IRanBidar", "sepehrazadi", "radiofarda", "farsivoa", "euronewspe",
        "VahidOnline", "mamlekate",
    ],
}


def credentials() -> tuple[int, str] | None:
    """api_id/api_hash from the environment or live/.telegram.json."""
    aid, ahash = os.environ.get("TELEGRAM_API_ID"), os.environ.get("TELEGRAM_API_HASH")
    if aid and ahash:
        return int(aid), ahash
    if CREDS_FILE.exists():
        try:
            d = json.loads(CREDS_FILE.read_text(encoding="utf-8"))
            return int(d["api_id"]), str(d["api_hash"])
        except Exception:                                         # noqa: BLE001
            return None
    return None


def have_credentials() -> bool:
    return credentials() is not None


async def _client():
    from telethon import TelegramClient

    creds = credentials()
    if creds is None:
        raise RuntimeError(
            "no Telegram credentials.\n"
            "  1. https://my.telegram.org -> API development tools\n"
            "  2. create an app, copy api_id and api_hash\n"
            f"  3. write them to {CREDS_FILE} as "
            '{"api_id": 123456, "api_hash": "..."}\n'
            "     or set TELEGRAM_API_ID / TELEGRAM_API_HASH"
        )
    api_id, api_hash = creds
    client = TelegramClient(str(SESSION), api_id, api_hash)
    await client.start()
    return client


async def fetch(channels: list[str], limit: int = 50, verbose: bool = True) -> int:
    """Pull the most recent `limit` messages per channel into news_raw."""
    client = await _client()
    stored = 0
    try:
        for ch in channels:
            try:
                entity = await client.get_entity(ch)
                rows = []
                async for m in client.iter_messages(entity, limit=limit):
                    if not m.message:
                        continue
                    rows.append((
                        ch, str(m.id),
                        m.date.isoformat() if m.date else None,
                        m.message, getattr(m, "views", None),
                    ))
                if rows:
                    with db.session() as con:
                        before = con.total_changes
                        con.executemany(
                            "INSERT OR IGNORE INTO news_raw "
                            "(channel,message_id,posted_at,text,views) "
                            "VALUES (?,?,?,?,?)", rows)
                        stored += con.total_changes - before
                if verbose:
                    log.info(f"  {ch:18s} {len(rows):3d} messages")
            except Exception as e:                                # noqa: BLE001
                if verbose:
                    log.warning(f"  {ch:18s} FAIL {type(e).__name__}: {str(e)[:50]}")
    finally:
        await client.disconnect()
    return stored


def status() -> None:
    with db.connect() as con:
        n = con.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
        last = con.execute("SELECT MAX(posted_at) FROM news_raw").fetchone()[0]
        per = con.execute(
            "SELECT channel, COUNT(*) c FROM news_raw GROUP BY channel "
            "ORDER BY c DESC LIMIT 5").fetchall()
    log.info(f"  news_raw rows : {n}")
    log.info(f"  latest post   : {last}")
    if per:
        log.info("  by channel    :", ", ".join(f"{r['channel']}={r['c']}" for r in per))
    log.info(f"  credentials   : {'yes' if have_credentials() else 'NO — see module docstring'}")
    log.info(f"  session file  : {'exists' if SESSION.exists() else 'not created yet'}")


def main() -> None:
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser(description="Telegram news ingestion")
    ap.add_argument("--check", action="store_true", help="report state, do not connect")
    ap.add_argument("--fetch", type=int, metavar="N", help="fetch N messages per channel")
    ap.add_argument("--market-only", action="store_true", help="only the 2 market channels")
    args = ap.parse_args()

    db.init()

    if args.check or not args.fetch:
        status()
        return

    chans = CHANNELS["market"] if args.market_only else CHANNELS["market"] + CHANNELS["general"]
    print(f"fetching {args.fetch} messages from {len(chans)} channels")
    n = asyncio.run(fetch(chans, args.fetch))
    print(f"\n{n} new messages stored")
    status()


if __name__ == "__main__":
    main()
