"""Per-headline, per-symbol impact analysis written by the local LLM.

`news_symbols` answers *which* symbols a headline touches. This module answers
the harder question the product kept promising: for every headline, what does
it mean for each symbol, in which direction, how strongly, and why?

One LLM call handles a batch of headlines and evaluates the whole symbol
universe for each one. Only non-neutral symbols are stored. A separate run
table remembers that a headline was analysed even when it had no impacts, so a
resume never silently repeats it.

Nothing here places an order or changes a score. The output is prose plus a
bounded direction/magnitude/confidence triple, with the model name recorded.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from live import db
import logging

log = logging.getLogger(__name__)

RUN_SOURCE = "model"
SOURCE_LEXICON = "lexicon"
SOURCE_RETRY = "retry"          # model failed; headline stays eligible for retry
FALLBACK_MODEL = "lexicon-fallback"
SOURCES = (RUN_SOURCE, SOURCE_LEXICON)
# A failed model attempt is a retry marker, not a completed run. 60 s lets the
# auto worker retry promptly once Ollama comes back, without hammering a down
# service every 30 s (the old 10-minute cooldown silently stalled re-analysis).
RETRY_COOLDOWN_SQL = "datetime('now','localtime','-60 seconds')"
ALLOWED_DIRECTIONS = {"positive", "negative"}

DDL = (
    """CREATE TABLE IF NOT EXISTS news_impact (
        channel     TEXT NOT NULL,
        message_id  TEXT NOT NULL,
        symbol      TEXT NOT NULL,
        source      TEXT NOT NULL DEFAULT 'model',
        direction   TEXT NOT NULL,
        magnitude   REAL NOT NULL,
        confidence  REAL NOT NULL,
        reason      TEXT NOT NULL,
        analysis    TEXT NOT NULL,
        model       TEXT NOT NULL,
        created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        PRIMARY KEY (channel, message_id, symbol, source)
    )""",
    """CREATE INDEX IF NOT EXISTS ix_news_impact_symbol
       ON news_impact(symbol, direction)""",
    """CREATE TABLE IF NOT EXISTS news_impact_feedback (
        channel     TEXT NOT NULL,
        message_id  TEXT NOT NULL,
        symbol      TEXT NOT NULL,
        user_id     TEXT NOT NULL,
        verdict     TEXT NOT NULL,   -- 'correct' | 'wrong'
        note        TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        PRIMARY KEY (channel, message_id, symbol, user_id)
    )""",
    """CREATE INDEX IF NOT EXISTS ix_news_impact_feedback_target
       ON news_impact_feedback(channel, message_id, symbol)""",
    """CREATE TABLE IF NOT EXISTS news_impact_run (
        channel     TEXT NOT NULL,
        message_id  TEXT NOT NULL,
        source      TEXT NOT NULL DEFAULT 'model',
        analyzed_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        n_impacts   INTEGER NOT NULL DEFAULT 0,
        model       TEXT NOT NULL,
        PRIMARY KEY (channel, message_id, source)
    )""",
)


_INIT_LOCK = threading.Lock()
_INITIALISED: set[str] = set()


def init(con: sqlite3.Connection) -> None:
    """Idempotent schema creation, run once per database file per process.

    CREATE TABLE IF NOT EXISTS is still a DDL statement: on a bind-mounted
    SQLite file it can take the writer lock. Calling it on every analysis made
    the engine cycle fail with "database is locked" while a headline was being
    analysed.
    """
    try:
        key = str(con.execute("PRAGMA database_list").fetchone()[2] or "main")
    except Exception:                                              # noqa: BLE001
        key = "main"
    with _INIT_LOCK:
        if key in _INITIALISED:
            return
        try:
            for stmt in DDL:
                con.execute(stmt)
        except sqlite3.OperationalError:
            # A read-only connection (a `mode=ro` URI, a bind-mounted book, a
            # replica) cannot run DDL. Callers reach `init` from read paths such
            # as `symbols.headlines_for`, so the table may legitimately be
            # absent on a database nobody was meant to migrate here. Read paths
            # must still work: they fall back to an empty impact join.
            #
            # Do NOT cache the failure key: a later writable connection should
            # get a real attempt.
            return
        _INITIALISED.add(key)


IMPACT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "impacts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "symbol": {"type": "string"},
                                "direction": {
                                    "type": "string",
                                    "enum": ["positive", "negative", "neutral"],
                                },
                                "magnitude": {"type": "number"},
                                "reason": {"type": "string"},
                                "analysis": {"type": "string"},
                                "confidence": {"type": "number"},
                            },
                            "required": ["symbol", "direction", "magnitude",
                                         "reason", "analysis", "confidence"],
                        },
                    },
                },
                "required": ["i", "impacts"],
            },
        }
    },
    "required": ["results"],
}


def _num(value, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out:                      # NaN
        return default
    return max(0.0, min(1.0, out))


def _text(value) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()


def _single_prompt(text: str, allowed: list[str]) -> str:
    """Compact prompt for one headline; a long answer on CPU times out."""
    return (
        "یک خبر بورسی را بررسی کن. فقط نمادهایی که خبر مستقیماً و روشن بر آن‌ها "
        "اثر اقتصادی دارد وارد impacts کن، **حداکثر ۳ نماد**. حتی اگر خبر سیستمیک "
        "یا جهانی است، باز هم حداکثر ۳ نماد بده؛ اگر اثر روشنی نیست impacts خالی "
        "بماند. reason و analysis هرکدام حداکثر ۸ کلمه. فقط JSON برگردان.\n"
        "دلار وقتی واحد پول است نماد USD نیست؛ USD فقط نرخ دلار ریال است. "
        "فارس/پارس/شتران کلمات معمولیاند مگر صریحاً نماد بورسی باشند.\n"
        "نمادهای مجاز (دقیقاً همانطور برگردان): " + "، ".join(allowed) +
        "\n\nخبر: " + _text(text).replace("\n", " ")[:500]
    )


def _clean(rows, allowed: set[str]) -> list[dict]:
    """Keep only symbols we know and judgements we can actually explain."""
    out: dict[str, dict] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sym = _text(row.get("symbol"))
        direction = _text(row.get("direction")).lower()
        reason = _text(row.get("reason"))
        analysis = _text(row.get("analysis"))
        if (sym not in allowed or direction not in ALLOWED_DIRECTIONS
                or len(reason) < 5 or len(analysis) < 10):
            continue
        item = {
            "symbol": sym,
            "direction": direction,
            "magnitude": _num(row.get("magnitude")),
            "confidence": _num(row.get("confidence")),
            "reason": reason[:400],
            "analysis": analysis[:1200],
        }
        previous = out.get(sym)
        if previous is None or item["confidence"] > previous["confidence"]:
            out[sym] = item
    return list(out.values())


_POSITIVE_WORDS = ("رشد", "افزایش", "سود", "حمایت", "تصویب", "گشایش",
                   "قرارداد", "صادرات", "بهبود", "رونق", "تقاضا", "آزادسازی")
_NEGATIVE_WORDS = ("کاهش", "زیان", "افت", "تعلیق", "توقف", "تحریم", "نگرانی",
                   "خسارت", "رکود", "ممنوع", )


def lexicon_impacts(text: str, allowed: Iterable[str]) -> list[dict]:
    """Deterministic, modest-confidence fallback when the model is unavailable.

    This is not a disguised LLM: it only uses the event lexicon and explicit
    positive/negative words, and it refuses to guess when a headline names
    several symbols or has no direction. Silence is still a valid result, but
    the headline is recorded so a later model run does not repeat it forever.
    """
    from live import events as E

    uni = set(allowed)
    raw = str(text or "")
    matched = [s for s in (E.match_symbols(raw) or []) if s in uni]
    direct = [s for s in uni if s and s in raw]
    syms = list(dict.fromkeys(matched + direct))
    trusted = [s for s in syms if E.trusted_symbol(raw, s)]
    candidates = trusted if len(trusted) == 1 else (syms if len(syms) == 1 else [])
    if not candidates:
        return []
    direction, magnitude, quote = "", 0.3, ""
    for ev in (E.extract_lexicon(text) or []):
        if ev.get("direction") in ALLOWED_DIRECTIONS:
            direction = ev["direction"]
            magnitude = _num(ev.get("magnitude"), 0.3) or 0.3
            quote = str(ev.get("quote") or "")
            break
    if not direction:
        low = raw
        hit = next((w for w in _POSITIVE_WORDS if w in low), "")
        if hit:
            direction, quote = "positive", hit
        else:
            hit = next((w for w in _NEGATIVE_WORDS if w in low), "")
            if hit:
                direction, quote = "negative", hit
    if not direction:
        return []
    word = quote or ("واژهٔ مثبت" if direction == "positive" else "واژهٔ منفی")
    reason = (f"واژهٔ «{word}» در متن خبر دیده شد و جهت اثر "
              f"{'مثبت' if direction == 'positive' else 'منفی'} ارزیابی شد.")
    analysis = ("این ارزیابی از واژگان خبر است، نه از مدل زبانی؛ "
                "فقط نشان میدهد متن در چه جهتی صحبت میکند و دلیلش کدام واژه است.")
    return [{"symbol": candidates[0], "direction": direction,
             "magnitude": round(max(0.1, min(0.6, magnitude)), 2),
             "confidence": 0.45, "reason": reason, "analysis": analysis}]


def _ollama_client(prompt: str, schema: dict, *, num_predict: int = 1600,
                   timeout: float = 240, retry_budget: int = 4096) -> dict:
    import requests as _requests
    from live import events as E

    def call(budget: int) -> str:
        payload = {
            "model": E.OLLAMA_MODEL,
            "stream": False,
            "format": schema,
            "think": False,
            "keep_alive": E.OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0, "num_ctx": E.OLLAMA_NUM_CTX,
                        "num_predict": budget},
            "messages": [{"role": "system", "content": prompt}],
        }
        r = _requests.post(f"{E.OLLAMA_URL}/api/chat", json=payload,
                           timeout=timeout)
        r.raise_for_status()
        return (r.json().get("message") or {}).get("content") or ""

    content = call(num_predict)
    if content.strip().startswith("{"):
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # A long answer can be cut off mid-object by num_predict. One retry
            # with a larger budget recovers it without losing the whole batch.
            bigger = min(retry_budget, num_predict * 2)
            if bigger > num_predict:
                content = call(bigger)
                if content.strip().startswith("{"):
                    return json.loads(content)
            raise
    return {}


def _prompt(chunk: list[dict], allowed: list[str]) -> str:
    from live import events as E

    items = "\n".join(
        f"{i}. " + _text(r["text"]).replace("\n", " ")[:500]
        for i, r in enumerate(chunk, 1))
    return (
        f"برای هر {len(chunk)} خبر، تک تک نمادهای مجاز را از نظر اثر خبر برآورد کن. "
        "برای هر نماد فقط اثر غیرخنثی (positive/negative) برگردان؛ "
        "نمادهای بدون اثر را حذف کن. reason یک دلیل کوتاه و قابل بررسی است؛ "
        "analysis دو تا سه جمله دربارهٔ مکانیزم اثر، افق زمانی و نکتهٔ احتیاط است. "
        "magnitude و confidence عددی بین ۰ و ۱اند. حتماً آرایه results با "
        f"{len(chunk)} آیتم برگردان، حتی اگر impacts خالی است. فقط JSON.\n"
        "نمادهای مجاز (دقیقاً همانطور برگردان): " + "، ".join(allowed) +
        "\n\n" + E.LINK_RULES + "\n\n" + E.symbol_context() +
        "\n\nخبرها:\n" + items
    )


def status(*, db_path: Path | str | None = None) -> dict:
    con = db.connect(db_path) if db_path else db.connect()
    try:
        init(con)
        runs = con.execute(
            "SELECT COUNT(*) FROM news_impact_run WHERE source IN (?,?)",
            SOURCES).fetchone()[0]
        impacts = con.execute(
            "SELECT COUNT(*) FROM news_impact WHERE source IN (?,?)",
            SOURCES).fetchone()[0]
        by_direction = {r[0]: r[1] for r in con.execute(
            "SELECT direction, COUNT(*) FROM news_impact WHERE source IN (?,?) "
            "GROUP BY direction", SOURCES)}
        return {"ok": True, "analyzed_headlines": runs, "impacts": impacts,
                "by_direction": by_direction, "pending": pending_count(con)}
    finally:
        con.close()


def pending_count(con: sqlite3.Connection | None = None) -> int:
    """Visible headlines (events or symbol links) not yet analysed.

    The auto worker analyses `only_linked=True` headlines, so this is the real
    remaining backlog shown in the UI — not the thousands of unrelated raw
    general-news items in `news_raw`.
    """
    own = con is None
    if own:
        con = db.connect()
    try:
        init(con)
        return int(con.execute(
            "SELECT COUNT(*) FROM ("
            " SELECT channel, message_id FROM events"
            " UNION"
            " SELECT channel, message_id FROM news_symbols"
            ") v WHERE NOT EXISTS ("
            " SELECT 1 FROM news_impact_run r"
            " WHERE r.channel=v.channel AND r.message_id=v.message_id"
            " AND r.source IN (?,?))", SOURCES).fetchone()[0])
    except sqlite3.Error:
        return 0
    finally:
        if own:
            con.close()


def analyze(*, client=None, limit: int | None = None, batch_size: int = 4,
            force: bool = False, only_linked: bool = True,
            db_path: Path | str | None = None, verbose: bool = False) -> dict:
    """Analyse headlines in batches. Injected clients keep tests offline."""
    from live import events as E
    from live.config import BENCHMARKS, UNIVERSE

    model = E.OLLAMA_MODEL
    fallback_mode = False
    if client is None:
        # One quick probe. Repeated backoff here made the auto worker look
        # frozen for ~100 seconds when the model service was simply down.
        available = bool(E.ollama_available())
        if not available:
            fallback_mode = True
            if verbose:
                log.warning("  ollama unavailable; using deterministic lexicon fallback",
                      flush=True)
        else:
            client = _ollama_client

    allowed = list(UNIVERSE) + list(BENCHMARKS)
    con = db.connect(db_path) if db_path else db.connect()
    try:
        init(con)
        parts = ["SELECT n.channel, n.message_id, n.text FROM news_raw n"]
        conditions = []
        if only_linked:
            # The news tab is fed by `events`, not only by `news_symbols`.
            # Analysing only linked headlines left most visible headlines
            # without an impact block, so either table makes a headline eligible.
            conditions.append(
                "(EXISTS (SELECT 1 FROM news_symbols ns"
                " WHERE ns.channel=n.channel AND ns.message_id=n.message_id)"
                " OR EXISTS (SELECT 1 FROM events e"
                " WHERE e.channel=n.channel AND e.message_id=n.message_id))")
        if not force:
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM news_impact_run r"
                " WHERE r.channel=n.channel AND r.message_id=n.message_id"
                " AND r.source IN (?,?))")
        # A failed model attempt is a retry marker, not a completed run.
        # Cooldown keeps a downed Ollama from being hammered every 30 s.
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM news_impact_run rr"
            " WHERE rr.channel=n.channel AND rr.message_id=n.message_id"
            " AND rr.source=? AND rr.analyzed_at > " + RETRY_COOLDOWN_SQL + ")")
        if conditions:
            parts.append(" WHERE " + " AND ".join(conditions))
        q = " ".join(parts) + " ORDER BY n.id DESC"
        if limit:
            q += " LIMIT ?"
        args = ((list(SOURCES) if not force else []) + [SOURCE_RETRY] +
                ([int(limit)] if limit else []))
        rows = con.execute(q, tuple(args)).fetchall()
    finally:
        con.close()

    out = {"ok": True, "headlines": len(rows), "analyzed": 0,
           "impacts": 0, "skipped_batches": 0, "model": model,
           "fallback": fallback_mode, "fallback_reason": ""}
    # Measured on qwen3.5:4b with num_predict=1600: four headlines fit the
    # response budget; eight produce a truncated answer and the whole batch is
    # silently skipped. Accepting a larger CLI value only creates lost work.
    size = max(1, min(int(batch_size), 4))
    for start in range(0, len(rows), size):
        chunk = rows[start:start + size]
        fallback_batch = fallback_mode
        by_index: dict[int, Any] = {}
        if not fallback_batch:
            try:
                raw = client(_prompt(chunk, allowed), IMPACT_SCHEMA)
                decisions = raw.get("results") if isinstance(raw, dict) else None
            except Exception as exc:                             # noqa: BLE001
                fallback_batch = True
                out["fallback_reason"] = f"{type(exc).__name__}: {exc}"
            else:
                if not isinstance(decisions, list):
                    fallback_batch = True
                    out["fallback_reason"] = "invalid model response"
                else:
                    for d in decisions:
                        if isinstance(d, dict) and str(d.get("i")).isdigit():
                            by_index[int(d["i"])] = d.get("impacts")
                    if by_index and max(by_index) == len(chunk) - 1 and 0 in by_index:
                        by_index = {k + 1: v for k, v in by_index.items()}
        if fallback_batch:
            out["fallback"] = True

        written = 0
        for attempt in range(3):
            try:
                con = db.connect(db_path) if db_path else db.connect()
                try:
                    init(con)
                    for i, row in enumerate(chunk, 1):
                        if fallback_batch:
                            impacts = lexicon_impacts(str(row["text"] or ""), allowed)
                            src, mdl = SOURCE_LEXICON, FALLBACK_MODEL
                        else:
                            impacts = _clean(by_index.get(i), set(allowed))
                            src, mdl = RUN_SOURCE, model
                        for old_src in SOURCES + (SOURCE_RETRY,):
                            con.execute(
                                "DELETE FROM news_impact WHERE channel=? AND "
                                "message_id=? AND source=?",
                                (row["channel"], row["message_id"], old_src))
                        for item in impacts:
                            con.execute(
                                "INSERT OR REPLACE INTO news_impact "
                                "(channel,message_id,symbol,source,direction,magnitude,"
                                " confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (row["channel"], row["message_id"], item["symbol"],
                                 src, item["direction"], item["magnitude"],
                                 item["confidence"], item["reason"], item["analysis"],
                                 mdl))
                        run_src = SOURCE_RETRY if fallback_batch else RUN_SOURCE
                        if not fallback_batch:
                            con.execute(
                                "DELETE FROM news_impact_run WHERE channel=? AND "
                                "message_id=? AND source=?",
                                (row["channel"], row["message_id"], SOURCE_RETRY))
                        con.execute(
                            "INSERT OR REPLACE INTO news_impact_run "
                            "(channel,message_id,source,n_impacts,model) VALUES (?,?,?,?,?)",
                            (row["channel"], row["message_id"], run_src, len(impacts), mdl))
                        written += 1
                        out["impacts"] += len(impacts)
                    con.commit()
                finally:
                    con.close()
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 2:
                    out["skipped_batches"] += 1
                    break
                time.sleep(0.5 * (2 ** attempt))
        out["analyzed"] += written
        if verbose:
            log.info(f"  analysed {out['analyzed']}/{len(rows)} headlines, "
                  f"{out['impacts']} impacts", flush=True)
    return out


def analyze_one(*, channel: str, message_id: str, client=None,
                force: bool = False,
                db_path: Path | str | None = None) -> dict:
    """Analyse exactly one headline; used by the per-headline UI button.

    The read connection is closed before the model call, and the write runs in
    a short BEGIN IMMEDIATE transaction with retry on a busy database. No
    connection is held open for the duration of an LLM request.
    """
    from live import events as E
    from live.config import BENCHMARKS, UNIVERSE

    allowed = list(UNIVERSE) + list(BENCHMARKS)
    con = db.connect(db_path) if db_path else db.connect()
    try:
        init(con)
        row = con.execute(
            "SELECT channel, message_id, text FROM news_raw"
            " WHERE channel=? AND message_id=?", (channel, message_id)).fetchone()
        if row is None:
            return {"ok": False, "error": "headline not found",
                    "channel": channel, "message_id": message_id}
        if not force and con.execute(
                "SELECT 1 FROM news_impact_run WHERE channel=? AND message_id=?"
                " AND source IN (?,?)",
                (channel, message_id, *SOURCES)).fetchone():
            prior = [dict(r) for r in con.execute(
                "SELECT symbol, direction, magnitude, confidence, reason,"
                " analysis, model FROM news_impact"
                " WHERE channel=? AND message_id=? AND source IN (?,?)",
                (channel, message_id, *SOURCES))]
            return {"ok": True, "analyzed": 0, "already": True,
                    "channel": channel, "message_id": message_id,
                    "impacts": prior, "model": ""}
    finally:
        con.close()

    # A single headline gets a larger response budget: a broad macro story
    # can legitimately list many symbols and a 1600-token answer gets cut
    # mid-JSON, which surfaced as JSONDecodeError in the UI.
    prompt = _single_prompt(str(row["text"] or ""), allowed)
    # A single headline needs a short answer. Asking for 4096 tokens on CPU
    # took >90 s and fell back to lexicon even with the model fully loaded; a
    # compact prompt + 900-token budget finishes in ~30 s. Keep a generous
    # timeout so a cold load plus inference still completes cleanly.
    single_timeout = float(os.environ.get("TSE_NEWS_ANALYZE_ONE_TIMEOUT_S", "180"))
    fn = client or (lambda p, sc: _ollama_client(
        p, sc, num_predict=900, timeout=single_timeout, retry_budget=1200))
    source, model, fallback_reason = RUN_SOURCE, E.OLLAMA_MODEL, ""

    # The model unloads after TSE_OLLAMA_KEEP_ALIVE (30m). A cold load plus
    # inference can exceed the bounded single-headline call, so wake the model
    # with the long probe first. This is not needed for injected test clients.
    warm_ok, warm_reason = True, ""
    if client is None:
        warm_ok, warm_reason = E._probe_ollama(
            timeout=max(60.0, min(120.0, single_timeout + 30)))
        E._OLLAMA_STATE.update(ok=warm_ok, ts=time.time(), reason=warm_reason)

    def use_fallback(reason: str) -> None:
        """Record a modest judgement — or honest silence — when model is down."""
        nonlocal source, model, fallback_reason, impacts
        impacts = lexicon_impacts(str(row["text"] or ""), allowed)
        source, model = SOURCE_LEXICON, FALLBACK_MODEL
        fallback_reason = reason

    impacts: list[dict] = []
    if not warm_ok:
        use_fallback(f"ollama unavailable: {warm_reason}")
    else:
        try:
            raw = fn(prompt, IMPACT_SCHEMA)
        except Exception as exc:                                  # noqa: BLE001
            use_fallback(f"{type(exc).__name__}: {exc}")
        else:
            decisions = raw.get("results") if isinstance(raw, dict) else None
            if not isinstance(decisions, list):
                use_fallback("invalid model response")
            else:
                by_index = {}
                for d in decisions:
                    if isinstance(d, dict) and str(d.get("i")).isdigit():
                        by_index[int(d["i"])] = d.get("impacts")
                if by_index and max(by_index) == 0 and 0 in by_index:
                    by_index = {k + 1: v for k, v in by_index.items()}
                impacts = _clean(by_index.get(1), set(allowed))[:3]

    for attempt in range(3):
        con = None
        try:
            con = db.connect(db_path) if db_path else db.connect()
            init(con)
            con.execute("BEGIN IMMEDIATE")
            for src in SOURCES + (SOURCE_RETRY,):
                con.execute("DELETE FROM news_impact WHERE channel=? AND message_id=?"
                            " AND source=?", (channel, message_id, src))
            con.execute("DELETE FROM news_impact_run WHERE channel=? AND message_id=?"
                        " AND source=?", (channel, message_id, SOURCE_RETRY))
            for item in impacts:
                con.execute(
                    "INSERT OR REPLACE INTO news_impact (channel,message_id,symbol,"
                    "source,direction,magnitude,confidence,reason,analysis,model)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (channel, message_id, item["symbol"], source,
                     item["direction"], item["magnitude"], item["confidence"],
                     item["reason"], item["analysis"], model))
            run_src = SOURCE_RETRY if fallback_reason else RUN_SOURCE
            con.execute("INSERT OR REPLACE INTO news_impact_run (channel,message_id,"
                        "source,n_impacts,model) VALUES (?,?,?,?,?)",
                        (channel, message_id, run_src, len(impacts), model))
            con.commit()
            return {"ok": True, "analyzed": 1, "already": False,
                    "channel": channel, "message_id": message_id,
                    "impacts": impacts, "model": model, "source": source,
                    "status": "inconclusive" if fallback_reason else "ok",
                    "fallback_reason": fallback_reason}
        except sqlite3.OperationalError as exc:
            if con is not None:
                try:
                    con.rollback()
                except Exception:                                  # noqa: BLE001
                    pass
            if "locked" not in str(exc).lower() or attempt == 2:
                return {"ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "channel": channel, "message_id": message_id}
            time.sleep(0.5 * (2 ** attempt))
        except Exception as exc:                                  # noqa: BLE001
            if con is not None:
                try:
                    con.rollback()
                except Exception:                                  # noqa: BLE001
                    pass
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                    "channel": channel, "message_id": message_id}
        finally:
            if con is not None:
                con.close()


FEEDBACK_VERDICTS = ("correct", "wrong")


def record_feedback(con, *, channel: str, message_id: str, symbol: str,
                    verdict: str, user_id: str, note: str = "") -> dict:
    """Store one user's verdict on a stored impact and return tallies.

    Feedback is display-quality data only: it never feeds the trading
    engine and never rewrites the stored analysis. One row per
    (headline, symbol, user); re-submitting replaces the previous verdict.
    The caller owns the transaction (use ``db.session()``).
    """
    if verdict not in FEEDBACK_VERDICTS:
        raise ValueError("verdict must be 'correct' or 'wrong'")
    init(con)
    exists = con.execute(
        "SELECT 1 FROM news_impact WHERE channel=? AND message_id=? AND symbol=?",
        (channel, message_id, symbol)).fetchone()
    if exists is None:
        raise ValueError("no stored impact for this headline and symbol")
    con.execute(
        "INSERT INTO news_impact_feedback"
        " (channel, message_id, symbol, user_id, verdict, note)"
        " VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(channel, message_id, symbol, user_id) DO UPDATE SET"
        " verdict=excluded.verdict, note=excluded.note,"
        " created_at=datetime('now','localtime')",
        (channel, message_id, symbol, str(user_id), verdict,
         str(note or "")[:500]))
    counts = {"correct": 0, "wrong": 0}
    for row in con.execute(
            "SELECT verdict, COUNT(*) FROM news_impact_feedback"
            " WHERE channel=? AND message_id=? AND symbol=?"
            " GROUP BY verdict", (channel, message_id, symbol)):
        if row[0] in counts:
            counts[row[0]] = int(row[1])
    return {"ok": True, "channel": channel, "message_id": message_id,
            "symbol": symbol, "verdict": verdict, "counts": counts}
