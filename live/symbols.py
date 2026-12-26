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
import sqlite3
import time

from live import db, events as E
import logging

log = logging.getLogger(__name__)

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

# Display-only macro benchmarks. Deliberately lower confidence than a
# company-name match: a generic word like «طلا» or «دلار» is a weak signal.
MACRO: dict[str, list[str]] = {
    "GOLD": ["طلا", "سکه", "اونس طلا", "قیمت طلا", "gold"],
    "USD": ["دلار", "دلار آمریکا", "نرخ دلار", "USD"],
}

# Tickers that are also everyday words. Kept in sync with events.AMBIGUOUS.
AMBIGUOUS = set(E.AMBIGUOUS)

SOURCE_CONFIDENCE = {
    "company": 0.90,
    "ticker": 0.70,
    "ticker_context": 0.55,
    "ticker_weak": 0.25,
    "macro": 0.45,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_symbols (
    channel     TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    source      TEXT NOT NULL,
    confidence  REAL NOT NULL,
    phrase      TEXT,
    impact      TEXT,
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

    for sym, names in MACRO.items():
        for name in names:
            if E._has_word(t, _normalise(name)):
                _add(sym, "macro", name)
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
        ns_have = {r[1] for r in con.execute("PRAGMA table_info(news_symbols)")}
        if "impact" not in ns_have:
            con.execute("ALTER TABLE news_symbols ADD COLUMN impact TEXT")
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
        log.info(f"news_raw {len(news):,} headlines | linked {n_headlines:,} "
              f"({n_headlines / max(1, len(news)):.1%}) | {n_links:,} links "
              f"| strict (>=0.55) {strict:,}")
        for k, v in sorted(by_source.items()):
            log.info(f"  {k:<16}{v:>6}")
    return out


def _has_table(con, name: str) -> bool:
    """True when `name` exists in the main schema, without touching it."""
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row is not None


def headlines_for(con: sqlite3.Connection, symbol: str, limit: int = 40,
                  min_confidence: float = 0.0,
                  model_only: bool = True) -> list[dict]:
    """Per-symbol news feed: raw headline + extracted event, if any.

    By default only Ollama-validated links are shown. The deterministic
    company/ticker/macro linker is kept in the database for provenance and
    backfill, but its name matches were the source of false positives (a
    football team called فولاد, «دلار» as the unit of an oil price). Pass
    ``model_only=False`` explicitly for rebuilds and hermetic tests.
    """
    # One headline can produce several `events` rows (one per matched lexicon
    # rule), and `events` has no unique key. A plain LEFT JOIN therefore
    # duplicated the headline N times and leaked events belonging to OTHER
    # symbols into this feed — inflating coverage and the strict/weak counts.
    # Pick exactly one event per headline, preferring one tagged with our symbol.
    # SQLite 3.46 (the python:3.13-slim image) cannot resolve the outer `ns`
    # alias inside a subquery in the LEFT JOIN ... ON clause. Pick the event
    # with a window function instead; it needs no correlated outer reference.
    from live import news_impact as NI

    NI.init(con)
    # On a read-only book the impact table may not exist (init cannot create it
    # there). Detect it once and drop the impact half of the union rather than
    # letting "no such table" break the whole symbol page.
    has_impact = _has_table(con, "news_impact")
    source_clause = (" AND ns.source IN ('model','impact')" if model_only else "")
    rows = con.execute(
        "WITH raw_links AS ("
        "  SELECT channel, message_id, symbol, source, confidence, phrase, impact"
        "  FROM news_symbols"
        + (" UNION ALL"
           "  SELECT channel, message_id, symbol, 'impact' AS source,"
           "         confidence, NULL AS phrase, NULL AS impact"
           "  FROM news_impact" if has_impact else "")
        + "),"
        "links AS ("
        "  SELECT *, ROW_NUMBER() OVER ("
        "    PARTITION BY channel, message_id, symbol"
        "    ORDER BY CASE WHEN source='model' THEN 0 ELSE 1 END"
        "  ) AS rn FROM raw_links"
        "),"
        "picked AS ("
        "  SELECT e.*, ROW_NUMBER() OVER ("
        "    PARTITION BY e.channel, e.message_id"
        "    ORDER BY CASE WHEN e.symbol = ? THEN 0 ELSE 1 END, e.id DESC"
        "  ) AS rn"
        "  FROM events e"
        ")"
        " SELECT n.channel, n.message_id, n.posted_at, n.text, n.views,"
        " ns.source, ns.confidence, ns.phrase, ns.impact,"
        " e.event_type, e.direction, e.magnitude, e.confidence AS ev_conf,"
        " e.model, e.symbol_source,"
        " ni.direction AS impact_direction, ni.magnitude AS impact_magnitude,"
        " ni.confidence AS impact_confidence, ni.reason AS impact_reason,"
        " ni.analysis AS impact_analysis, ni.model AS impact_model"
        " FROM links ns"
        " JOIN news_raw n ON n.channel = ns.channel AND n.message_id = ns.message_id"
        " LEFT JOIN picked e ON e.channel = n.channel"
        "   AND e.message_id = n.message_id AND e.rn = 1"
        + (" LEFT JOIN news_impact ni ON ni.channel = n.channel"
           "   AND ni.message_id = n.message_id AND ni.symbol = ?"
           "   AND ni.source IN ('model','lexicon')" if has_impact
           else " LEFT JOIN (SELECT NULL AS channel, NULL AS message_id,"
                " NULL AS symbol, NULL AS direction, NULL AS magnitude,"
                " NULL AS confidence, NULL AS reason, NULL AS analysis,"
                " NULL AS model, NULL AS source WHERE 0) ni"
                " ON ni.channel = n.channel") +         " WHERE ns.rn = 1 AND ns.symbol = ?"
        "   AND (ns.source = 'impact' OR ns.confidence >= ?)" + source_clause +
        " ORDER BY n.posted_at DESC, ns.confidence DESC LIMIT ?",
        ((symbol, symbol, symbol, min_confidence, limit) if has_impact
         else (symbol, symbol, min_confidence, limit))).fetchall()
    return [dict(r) for r in rows]


def clean_deterministic_links(verbose: bool = True) -> dict:
    """Remove legacy links that the new hard guards would reject.

    This is the fast, offline half of the fix: it cleans the existing corpus
    immediately, while Ollama handles every new headline. It uses the same
    guards as ``events.normalise_model_links`` so the two paths cannot drift.
    """
    from live import events as E

    with db.connect() as con:
        have = {r[1] for r in con.execute("PRAGMA table_info(news_symbols)")}
        if "impact" not in have:
            con.execute("ALTER TABLE news_symbols ADD COLUMN impact TEXT")
        rows = con.execute(
            "SELECT ns.channel, ns.message_id, ns.symbol, n.text "
            "FROM news_symbols ns JOIN news_raw n "
            "ON n.channel = ns.channel AND n.message_id = ns.message_id "
            ).fetchall()
        removed = 0
        for r in rows:
            sym, text = r["symbol"], str(r["text"] or "")
            drop = False
            if sym in E.AMBIGUOUS and not E.trusted_symbol(text, sym):
                drop = True
            if sym == "USD":
                t = E._normalise(text)
                fx = ("دلار آزاد", "نرخ دلار", "قیمت دلار", "بازار ارز",
                      "ریال", "دلار تهران", "دلار در بازار")
                drop = not any(E._has_word(t, E._normalise(k)) for k in fx)
            if sym == "GOLD":
                t = E._normalise(text)
                gold = ("طلای ۱۸ عیار", "طلای 18 عیار", "قیمت طلا",
                        "گرم طلا", "طلای داخلی", "بازار طلا")
                drop = not any(E._has_word(t, E._normalise(k)) for k in gold)
            if drop:
                con.execute(
                    "DELETE FROM news_symbols WHERE channel = ? "
                    "AND message_id = ? AND symbol = ?",
                    (r["channel"], r["message_id"], sym))
                removed += 1
    out = {"checked": len(rows), "removed": removed}
    if verbose:
        log.info(f"checked {out['checked']} legacy links, removed {removed}")
    return out


def relink_llm(limit: int | None = None, batch_size: int = 8,
               verbose: bool = True) -> dict:
    """Relink stored headlines with Ollama (display-only, high precision).

    The live tick asks the model for display links in the same call that
    extracts events. This applies that judgement to historical links that were
    produced by the deterministic linker, which attached «دلار» from an oil
    price and the ticker «خودرو» from an ordinary noun. Only headlines that
    already carry a link are revisited; a failed batch keeps its old links.
    """
    import json as _json
    import requests as _requests
    from live import events as E
    from live.config import BENCHMARKS, UNIVERSE

    available = False
    for attempt in range(4):
        available = E.ollama_available(force=True)
        if available:
            break
        if verbose:
            log.warning(f"  ollama probe failed ({E._OLLAMA_STATE.get('reason', '')}), "
                  f"retry {attempt + 1}/4")
        time.sleep(10 * (attempt + 1))
    if not available:
        return {"ok": False, "error": "ollama unavailable",
                "reason": E._OLLAMA_STATE.get("reason", "")}

    allowed = list(UNIVERSE) + list(BENCHMARKS)
    with db.connect() as con:
        have = {r[1] for r in con.execute("PRAGMA table_info(news_symbols)")}
        if "impact" not in have:
            con.execute("ALTER TABLE news_symbols ADD COLUMN impact TEXT")
        q = (
            "SELECT n.channel, n.message_id, n.text FROM news_raw n "
            "JOIN news_symbols ns ON ns.channel = n.channel "
            "AND ns.message_id = n.message_id "
            "WHERE NOT EXISTS (SELECT 1 FROM news_symbols done "
            "  WHERE done.channel = n.channel AND done.message_id = n.message_id "
            "  AND done.source = 'model') "
            "GROUP BY n.channel, n.message_id, n.text "
            "ORDER BY n.id DESC" + (" LIMIT ?" if limit else "")
        )
        rows = con.execute(q, (int(limit),) if limit else ()).fetchall()

    # A JSON schema is not optional here: with plain "format": "json" the model
    # returned a single object for the first headline and stopped. The schema
    # forces one result per headline in every batch.
    link_schema = {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "i": {"type": "integer"},
                        "symbols": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "symbol": {"type": "string"},
                                    "confidence": {"type": "number"},
                                    "impact": {
                                        "type": "string",
                                        "enum": ["positive", "negative", "unknown"],
                                    },
                                },
                                "required": ["symbol", "confidence", "impact"],
                            },
                        },
                    },
                    "required": ["i", "symbols"],
                },
            }
        },
        "required": ["results"],
    }

    out = {"ok": True, "headlines": len(rows), "relinked": 0,
           "links": 0, "skipped_batches": 0, "empty": 0}
    batch = max(1, min(int(batch_size), 12))
    for start in range(0, len(rows), batch):
        chunk = rows[start:start + batch]
        n = len(chunk)
        items = "\n".join(
            f"{i}. " + str(r["text"] or "").replace("\n", " ")[:500]
            for i, r in enumerate(chunk, 1))
        prompt = (
            f"برای هر {n} خبر نمادهای مرتبط را مشخص کن. حتماً آرایه results "
            f"با {n} آیتم برگردان، حتی اگر symbols خالی است. فقط JSON.\n"
            "نامهای مجاز (دقیقاً همانطور برگردان): " + "، ".join(allowed) +
            "\n\n" + E.LINK_RULES + "\n\n" + E.symbol_context() +
            "\n\n" + E.LINK_EXAMPLES + "\n\nخبرها:\n" + items)
        payload = {
            "model": E.OLLAMA_MODEL, "stream": False, "format": link_schema,
            "think": False, "keep_alive": E.OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0, "num_ctx": E.OLLAMA_NUM_CTX,
                     "num_predict": 768},
            "messages": [{"role": "system", "content": prompt}],
        }
        try:
            r = _requests.post(f"{E.OLLAMA_URL}/api/chat", json=payload,
                               timeout=180)
            r.raise_for_status()
            content = (r.json().get("message") or {}).get("content") or ""
            decisions = (_json.loads(content).get("results")
                         if content.strip().startswith("{") else None)
        except Exception:                                   # noqa: BLE001
            out["skipped_batches"] += 1
            continue
        if not isinstance(decisions, list):
            out["skipped_batches"] += 1
            continue
        by_index = {}
        for d in decisions:
            if isinstance(d, dict) and str(d.get("i")).isdigit():
                by_index[int(d["i"])] = d.get("symbols")
        # The model's schema output is 0-based even though the prompt numbers
        # headlines from 1. Accept either convention, never mix them.
        if by_index and max(by_index) == n - 1 and 0 in by_index:
            by_index = {k + 1: v for k, v in by_index.items()}
        changed = 0
        for attempt in range(3):
            try:
                with db.session() as con:
                    for i, row in enumerate(chunk, 1):
                        if i not in by_index:
                            continue
                        links = E.normalise_model_links(
                            by_index[i], text=str(row["text"] or ""))
                        con.execute(
                            "DELETE FROM news_symbols WHERE channel = ? AND message_id = ?",
                            (row["channel"], row["message_id"]))
                        for h in links:
                            con.execute(
                                "INSERT OR REPLACE INTO news_symbols "
                                "(channel,message_id,symbol,source,confidence,phrase,impact) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (row["channel"], row["message_id"], h["symbol"],
                                 h["source"], h["confidence"], h["phrase"],
                                 h.get("impact")))
                        changed += 1
                        out["links"] += len(links)
                        if not links:
                            out["empty"] += 1
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 2:
                    raise
                if verbose:
                    log.info(f"  database locked, retry {attempt + 1}/3")
                time.sleep(5 * (attempt + 1))
        out["relinked"] += changed
        if verbose:
            log.info(f"  relinked {out['relinked']}/{min(start + batch, len(rows))} "
                  f"headlines, {out['links']} links")
    return out


if __name__ == "__main__":
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean-links", action="store_true",
                    help="remove legacy links rejected by the new guards")
    ap.add_argument("--relink-llm", action="store_true",
                    help="relink stored headlines with Ollama (display only)")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--batch-size", type=int, default=8)
    a = ap.parse_args()
    db.init()
    if a.clean_links:
        print(clean_deterministic_links())
    elif a.relink_llm:
        print(relink_llm(limit=a.limit, batch_size=a.batch_size))
    else:
        rebuild()
