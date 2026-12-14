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
import sqlite3
import threading
import time
from pathlib import Path

from live import db

RUN_SOURCE = "model"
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


def _ollama_client(prompt: str, schema: dict, *, num_predict: int = 1600) -> dict:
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
        r = _requests.post(f"{E.OLLAMA_URL}/api/chat", json=payload, timeout=240)
        r.raise_for_status()
        return (r.json().get("message") or {}).get("content") or ""

    content = call(num_predict)
    if content.strip().startswith("{"):
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # A long answer can be cut off mid-object by num_predict. One retry
            # with a larger budget recovers it without losing the whole batch.
            bigger = min(4096, num_predict * 2)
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
            "SELECT COUNT(*) FROM news_impact_run WHERE source=?",
            (RUN_SOURCE,)).fetchone()[0]
        impacts = con.execute(
            "SELECT COUNT(*) FROM news_impact WHERE source=?",
            (RUN_SOURCE,)).fetchone()[0]
        by_direction = {r[0]: r[1] for r in con.execute(
            "SELECT direction, COUNT(*) FROM news_impact WHERE source=? "
            "GROUP BY direction", (RUN_SOURCE,))}
        return {"ok": True, "analyzed_headlines": runs, "impacts": impacts,
                "by_direction": by_direction}
    finally:
        con.close()


def analyze(*, client=None, limit: int | None = None, batch_size: int = 4,
            force: bool = False, only_linked: bool = True,
            db_path: Path | str | None = None, verbose: bool = False) -> dict:
    """Analyse headlines in batches. Injected clients keep tests offline."""
    from live import events as E
    from live.config import BENCHMARKS, UNIVERSE

    model = E.OLLAMA_MODEL
    if client is None:
        available = False
        for attempt in range(4):
            available = E.ollama_available(force=True)
            if available:
                break
            if verbose:
                print(f"  ollama probe failed ({E._OLLAMA_STATE.get('reason', '')}), "
                      f"retry {attempt + 1}/4", flush=True)
            time.sleep(10 * (attempt + 1))
        if not available:
            return {"ok": False, "error": "ollama unavailable",
                    "reason": E._OLLAMA_STATE.get("reason", "")}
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
                " AND r.source=?)")
        if conditions:
            parts.append(" WHERE " + " AND ".join(conditions))
        q = " ".join(parts) + " ORDER BY n.id DESC"
        if limit:
            q += " LIMIT ?"
        args = ([RUN_SOURCE] if not force else []) + ([int(limit)] if limit else [])
        rows = con.execute(q, tuple(args)).fetchall()
    finally:
        con.close()

    out = {"ok": True, "headlines": len(rows), "analyzed": 0,
           "impacts": 0, "skipped_batches": 0, "model": model}
    # Measured on qwen3.5:4b with num_predict=1600: four headlines fit the
    # response budget; eight produce a truncated answer and the whole batch is
    # silently skipped. Accepting a larger CLI value only creates lost work.
    size = max(1, min(int(batch_size), 4))
    for start in range(0, len(rows), size):
        chunk = rows[start:start + size]
        try:
            raw = client(_prompt(chunk, allowed), IMPACT_SCHEMA)
            decisions = raw.get("results") if isinstance(raw, dict) else None
        except Exception:                                    # noqa: BLE001
            out["skipped_batches"] += 1
            continue
        if not isinstance(decisions, list):
            out["skipped_batches"] += 1
            continue
        by_index = {}
        for d in decisions:
            if isinstance(d, dict) and str(d.get("i")).isdigit():
                by_index[int(d["i"])] = d.get("impacts")
        if by_index and max(by_index) == len(chunk) - 1 and 0 in by_index:
            by_index = {k + 1: v for k, v in by_index.items()}

        written = 0
        for attempt in range(3):
            try:
                con = db.connect(db_path) if db_path else db.connect()
                try:
                    init(con)
                    for i, row in enumerate(chunk, 1):
                        impacts = _clean(by_index.get(i), set(allowed))
                        con.execute(
                            "DELETE FROM news_impact WHERE channel=? AND message_id=? "
                            "AND source=?",
                            (row["channel"], row["message_id"], RUN_SOURCE))
                        for item in impacts:
                            con.execute(
                                "INSERT OR REPLACE INTO news_impact "
                                "(channel,message_id,symbol,source,direction,magnitude,"
                                " confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (row["channel"], row["message_id"], item["symbol"],
                                 RUN_SOURCE, item["direction"], item["magnitude"],
                                 item["confidence"], item["reason"], item["analysis"],
                                 model))
                        con.execute(
                            "INSERT OR REPLACE INTO news_impact_run "
                            "(channel,message_id,source,n_impacts,model) VALUES (?,?,?,?,?)",
                            (row["channel"], row["message_id"], RUN_SOURCE,
                             len(impacts), model))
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
            print(f"  analysed {out['analyzed']}/{len(rows)} headlines, "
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
                " AND source=?", (channel, message_id, RUN_SOURCE)).fetchone():
            prior = [dict(r) for r in con.execute(
                "SELECT symbol, direction, magnitude, confidence, reason,"
                " analysis, model FROM news_impact"
                " WHERE channel=? AND message_id=? AND source=?",
                (channel, message_id, RUN_SOURCE))]
            return {"ok": True, "analyzed": 0, "already": True,
                    "channel": channel, "message_id": message_id,
                    "impacts": prior, "model": ""}
    finally:
        con.close()

    # A single headline gets a larger response budget: a broad macro story
    # can legitimately list many symbols and a 1600-token answer gets cut
    # mid-JSON, which surfaced as JSONDecodeError in the UI.
    prompt = (_prompt([dict(row)], allowed) +
              "\n\nبرای همین تک خبر، reason را یک جمله و analysis را حداکثر "
              "دو جملهٔ کوتاه نگه دار تا پاسخ JSON کامل بماند.")
    fn = client or (lambda p, sc: _ollama_client(p, sc, num_predict=4096))
    try:
        raw = fn(prompt, IMPACT_SCHEMA)
    except Exception as exc:                                      # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "channel": channel, "message_id": message_id}
    decisions = raw.get("results") if isinstance(raw, dict) else None
    if not isinstance(decisions, list):
        return {"ok": False, "error": "invalid model response",
                "channel": channel, "message_id": message_id}
    by_index = {}
    for d in decisions:
        if isinstance(d, dict) and str(d.get("i")).isdigit():
            by_index[int(d["i"])] = d.get("impacts")
    if by_index and max(by_index) == 0 and 0 in by_index:
        by_index = {k + 1: v for k, v in by_index.items()}
    impacts = _clean(by_index.get(1), set(allowed))
    model = E.OLLAMA_MODEL

    for attempt in range(3):
        con = None
        try:
            con = db.connect(db_path) if db_path else db.connect()
            init(con)
            con.execute("BEGIN IMMEDIATE")
            con.execute("DELETE FROM news_impact WHERE channel=? AND message_id=?"
                        " AND source=?", (channel, message_id, RUN_SOURCE))
            for item in impacts:
                con.execute(
                    "INSERT OR REPLACE INTO news_impact (channel,message_id,symbol,"
                    "source,direction,magnitude,confidence,reason,analysis,model)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (channel, message_id, item["symbol"], RUN_SOURCE,
                     item["direction"], item["magnitude"], item["confidence"],
                     item["reason"], item["analysis"], model))
            con.execute("INSERT OR REPLACE INTO news_impact_run (channel,message_id,"
                        "source,n_impacts,model) VALUES (?,?,?,?,?)",
                        (channel, message_id, RUN_SOURCE, len(impacts), model))
            con.commit()
            return {"ok": True, "analyzed": 1, "already": False,
                    "channel": channel, "message_id": message_id,
                    "impacts": impacts, "model": model}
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
