"""Deterministic news-to-symbol linking, separate from the trading gate.

Why this module exists
----------------------
`live/events.py` deliberately attaches a symbol to only 14 of 718 events (1.9%).
That is not a bug: `trusted_symbol()` is conservative on purpose, because a bare
ticker match produced 12 false شتران events that were all datelines. A wrong
symbol attached to a macro headline could move a position, so the trading path
must stay strict.

But a per-symbol research tab needs *display* links, and there the cost of a
wrong link is only a wrong label — not a wrong trade. So this module builds a
separate, wider mapping with an explicit source and confidence on every row:

    company        unambiguous multi-word company name         0.90
    ticker         unambiguous ticker                         0.70
    ticker_context ambiguous ticker + nearby market term     0.55  (strict gate)
    ticker_weak    ambiguous ticker, no market context       0.25  (display only)

The UI must label these differently. Nothing here feeds the trading engine.

Also fixes a wrong alias in `events.SYMBOL_ALIASES`: میدکو was mapped to
"معدنی و صنعتی چادرملو", which is کچاد, not میدکو.

    python -m live.symbols             # rebuild news_symbols + annotate events
"""

from __future__ import annotations

import argparse
import re
import sqlite3

from live import db, events as E
from live.config import UNIVERSE

# Unambiguous multi-word company names. These are safe on a bare match.
COMPANY: dict[str, list[str]] = {
    "بپاس": ["بیمه پاسارگاد"],
    "تاپیکو": ["نفت و گاز و پتروشیمی تامین", "نفت و گاز تامین"],
    "خودرو": ["ایران خودرو", "خودروسازی"],
    "شبندر": ["پالایش نفت بندرعباس", "پالایشگاه بندرعباس"],
    "شتران": ["پالایش نفت تهران", "پالایشگاه تهران"],
    "شستا": ["سرمایه گذاری تامین اجتماعی", "تامین اجتماعی"],
    "شپنا": ["پالایش نفت اصفهان", "پالایشگاه اصفهان"],
    "فارس": ["پتروشیمی خلیج فارس", "صنایع پتروشیمی خلیج فارس"],
    "فملی": ["ملی صنایع مس ایران", "صنایع مس ایران", "شرکت مس"],
    "فولاد": ["فولاد مبارکه", "فولاد مبارکه اصفهان"],
    "مارون": ["پتروشیمی مارون"],
    "میدکو": ["توسعه معادن", "خاورمیانه معدنی", "میدکو"],
    "وامید": ["مدیریت سرمایه گذاری امید", "گروه امید"],
    "وبملت": ["بانک ملت"],
    "وغدیر": ["سرمایه گذاری غدیر", "هلدینگ غدیر"],
    "پارس": ["پتروشیمی پارس"],
    "پارسان": ["نفت و گاز پارسیان", "گسترش نفت و گاز پارسیان"],
    "کچاد": ["چادرملو", "معدنی و صنعتی چادرملو"],
    "کگل": ["گل گهر", "معدنی و صنعتی گل گهر"],
    "کگهر": ["گهر زمین", "گهرزمین", "معدنی و صنعتی گهرزمین"],
}

# Tickers that are also everyday words. Kept in sync with events.AMBIGUOUS.
AMBIGUOUS = set(E.AMBIGUOUS)

SOURCE_CONFIDENCE = {
    "company": 0.90,
    "ticker": 0.70,
    "ticker_context": 0.55,
    "ticker_weak": 0.25,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_symbols (
    channel     TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    source      TEXT NOT NULL,
    confidence  REAL NOT NULL,
    phrase      TEXT,
    PRIMARY KEY (channel, message_id, symbol)
);
CREATE INDEX IF NOT EXISTS ix_news_symbols_symbol ON news_symbols(symbol);
"""


def _normalise(t: str) -> str:
    return E._normalise(t or "")


def link(text: str) -> list[dict]:
    """Return all symbol links for a headline, best confidence first.

    Display-only. `trusted_symbol()` is used for the ambiguous case so the
    strict trading rule and the display link agree on what 'safe' means.
    """
    t = _normalise(text)
    out: dict[str, dict] = {}

    def _add(sym: str, source: str, phrase: str) -> None:
        conf = SOURCE_CONFIDENCE[source]
        prev = out.get(sym)
        if prev is None or conf > prev["confidence"]:
            out[sym] = {"symbol": sym, "source": source,
                        "confidence": conf, "phrase": phrase}

    for sym, names in COMPANY.items():
        for name in names:
            n = _normalise(name)
            if E._has_word(t, n):
                _add(sym, "company", name)
                break

    for sym, aliases in E.SYMBOL_ALIASES.items():
        for a in aliases:
            n = _normalise(a)
            if not E._has_word(t, n):
                continue
            if sym in AMBIGUOUS:
                src = "ticker_context" if E.trusted_symbol(text, sym) else "ticker_weak"
            else:
                src = "ticker"
            _add(sym, src, a)
            break

    return sorted(out.values(), key=lambda x: -x["confidence"])


def rebuild(verbose: bool = True) -> dict:
    """Scan every news_raw headline and populate `news_symbols`.

    Idempotent: the table is cleared and rebuilt. Also annotates `events` with
    `symbol_source` for rows that already carry a strict symbol.
    """
    with db.connect() as con:
        con.executescript(SCHEMA)
        have = {r[1] for r in con.execute("PRAGMA table_info(events)")}
        if "symbol_source" not in have:
            con.execute("ALTER TABLE events ADD COLUMN symbol_source TEXT")
        con.execute("DELETE FROM news_symbols")

        news = con.execute(
            "SELECT channel, message_id, text FROM news_raw").fetchall()

        n_links = 0
        n_headlines = 0
        for r in news:
            hits = link(r["text"])
            if not hits:
                continue
            n_headlines += 1
            for h in hits:
                con.execute(
                    "INSERT OR REPLACE INTO news_symbols "
                    "(channel, message_id, symbol, source, confidence, phrase) "
                    "VALUES (?,?,?,?,?,?)",
                    (r["channel"], r["message_id"], h["symbol"],
                     h["source"], h["confidence"], h["phrase"]))
                n_links += 1

        # Existing strict symbols came from the model or a strict ticker match.
        con.execute(
            "UPDATE events SET symbol_source = "
            "CASE WHEN model IN ('ollama','llm') THEN 'model' ELSE 'lexicon' END "
            "WHERE symbol IS NOT NULL AND TRIM(symbol) <> '' "
            "AND (symbol_source IS NULL OR symbol_source = '')")

        by_source = {r["source"]: r["n"] for r in con.execute(
            "SELECT source, COUNT(*) n FROM news_symbols GROUP BY source")}
        by_symbol = con.execute(
            "SELECT COUNT(DISTINCT symbol) FROM news_symbols").fetchone()[0]
        strict = con.execute(
            "SELECT COUNT(*) FROM news_symbols WHERE confidence >= 0.55").fetchone()[0]

    out = {"headlines": len(news), "headlines_linked": n_headlines,
           "links": n_links, "symbols_covered": by_symbol,
           "strict_links": strict, "by_source": by_source}
    if verbose:
        print(f"news_raw {len(news):,} headlines | linked {n_headlines:,} "
              f"({n_headlines / max(1, len(news)):.1%}) | {n_links:,} links "
              f"| strict (>=0.55) {strict:,}")
        for k, v in sorted(by_source.items()):
            print(f"  {k:<16}{v:>6}")
    return out


def headlines_for(con: sqlite3.Connection, symbol: str, limit: int = 40,
                  min_confidence: float = 0.0) -> list[dict]:
    """Per-symbol news feed: raw headline + extracted event, if any.

    Falls back to `symbol_events` (official exchange notices) through the API
    layer; this function handles only the news corpus.
    """
    # One headline can produce several `events` rows (one per matched lexicon
    # rule), and `events` has no unique key. A plain LEFT JOIN therefore
    # duplicated the headline N times and leaked events belonging to OTHER
    # symbols into this feed — inflating coverage and the strict/weak counts.
    # Pick exactly one event per headline, preferring one tagged with our symbol.
    # SQLite 3.46 (the python:3.13-slim image) cannot resolve the outer `ns`
    # alias inside a subquery in the LEFT JOIN ... ON clause. Pick the event
    # with a window function instead; it needs no correlated outer reference.
    rows = con.execute(
        "WITH picked AS ("
        "  SELECT e.*, ROW_NUMBER() OVER ("
        "    PARTITION BY e.channel, e.message_id"
        "    ORDER BY CASE WHEN e.symbol = ? THEN 0 ELSE 1 END, e.id DESC"
        "  ) AS rn"
        "  FROM events e"
        ")"
        " SELECT n.channel, n.message_id, n.posted_at, n.text, n.views,"
        " ns.source, ns.confidence, ns.phrase,"
        " e.event_type, e.direction, e.magnitude, e.confidence AS ev_conf,"
        " e.model, e.symbol_source"
        " FROM news_symbols ns"
        " JOIN news_raw n ON n.channel = ns.channel AND n.message_id = ns.message_id"
        " LEFT JOIN picked e ON e.channel = n.channel"
        "   AND e.message_id = n.message_id AND e.rn = 1"
        " WHERE ns.symbol = ? AND ns.confidence >= ?"
        " ORDER BY n.posted_at DESC, ns.confidence DESC LIMIT ?",
        (symbol, symbol, min_confidence, limit)).fetchall()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    a = ap.parse_args()
    db.init()
    rebuild()
