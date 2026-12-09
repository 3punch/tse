"""Phase 3D.1 — Ollama inference reliability and engine budget.

Covers the four confirmed defects from Phase 3D:

  P1-1  probe timeout shorter than cold load (20 s vs 52 s measured)
  P1-2  keep_alive shorter than the 600 s news-tick interval
  P1-3  item-count budget assuming 1.5 s/item when the measured cost is 11 s,
        plus news inference running under engine._lock
  P1-4  a failed inference permanently marking a headline as irrelevant

All HTTP is mocked, every database is temporary, and no test performs real
inference or live collection.
"""

from __future__ import annotations

import time

import pytest
import requests

from live import db, engine, events

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))
    yield path
    # Never leak a deadline into another test.
    events._BUDGET["deadline"] = None


@pytest.fixture(autouse=True)
def _reset_ollama_state():
    events._OLLAMA_STATE.update(ok=None, ts=0.0, reason="")
    events._TRACE["backend"], events._TRACE["reason"] = None, ""
    events._TRACE["links"] = None
    events._BUDGET["deadline"] = None
    yield
    events._OLLAMA_STATE.update(ok=None, ts=0.0, reason="")
    events._BUDGET["deadline"] = None


def _seed(con, n: int, text: str = "نماد فولاد در بورس متوقف شد") -> None:
    for i in range(n):
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('sena',?, '2026-12-02T08:00:00+00:00', ?)",
            (f"m{i}", text))


# A headline the lexicon does not match. Retry tests must use this: if the
# fallback lexicon stores an event, `e.id IS NULL` excludes the row from ever
# being reconsidered, which would mask the retry path under test.
NEUTRAL = "هوای تهران امروز بارانی است"


class _Resp:
    def __init__(self, status_code: int = 200, body: dict | None = None):
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


# ---------------------------------------------------------------------------
# P1-1 — probe timeout must exceed the cold-load time
# ---------------------------------------------------------------------------


def test_probe_default_timeout_is_above_measured_cold_load(monkeypatch):
    captured = {}

    def fake_post(url, json=None, timeout=None, **kw):
        captured.update(url=url, timeout=timeout, body=json)
        return _Resp(200, {})

    monkeypatch.setattr(events.requests, "post", fake_post)
    ok, why = events._probe_ollama()

    assert ok is True and why == ""
    # Phase 3D measured 52.15 s cold load; 20 s aborted the load itself.
    assert captured["timeout"] >= 60
    assert captured["timeout"] == events.OLLAMA_PROBE_TIMEOUT_S


def test_probe_uses_the_configured_constant(monkeypatch):
    monkeypatch.setattr(events, "OLLAMA_PROBE_TIMEOUT_S", 123.0)
    seen = {}
    monkeypatch.setattr(events.requests, "post",
                        lambda url, json=None, timeout=None, **k:
                        (seen.update(timeout=timeout), _Resp(200, {}))[1])
    events._probe_ollama()
    assert seen["timeout"] == 123.0


def test_genuine_connection_failure_still_falls_back(monkeypatch, temp_db):
    def boom(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(events.requests, "post", boom)
    with db.session() as con:
        _seed(con, 1)

    out = events.run_detailed("auto", limit=5)

    # The lexicon still produced a result and the failure is reported, not hidden.
    assert out["backends"] == {"lexicon": 1}
    assert "ConnectionError" in out["fallback_reason"]
    assert out["failed"] == 1


def test_probe_is_not_retried_within_one_batch(monkeypatch, temp_db):
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(events.requests, "post", boom)
    with db.session() as con:
        _seed(con, 5)

    events.run_detailed("auto", limit=5)

    # One probe for the whole batch; the negative result is cached.
    assert calls["n"] == 1


# ---------------------------------------------------------------------------
# P1-2 — keep_alive on both requests
# ---------------------------------------------------------------------------


def test_probe_and_extraction_send_the_same_keep_alive(monkeypatch):
    seen = []

    def fake_post(url, json=None, timeout=None, **kw):
        seen.append((url, json.get("keep_alive")))
        if url.endswith("/api/generate"):
            return _Resp(200, {})
        return _Resp(200, {"message": {"content": '{"relevant": false}'}})

    monkeypatch.setattr(events.requests, "post", fake_post)

    events._probe_ollama()
    events.extract_ollama("نماد فولاد متوقف شد")

    assert len(seen) == 2
    assert seen[0][0].endswith("/api/generate")
    assert seen[1][0].endswith("/api/chat")
    for url, keep in seen:
        assert keep == events.OLLAMA_KEEP_ALIVE, url
    # 30 m comfortably exceeds the 600 s news-tick interval.
    assert events.OLLAMA_KEEP_ALIVE == "30m"


def test_keep_alive_is_never_left_to_the_ollama_default(monkeypatch):
    bodies = []
    monkeypatch.setattr(events.requests, "post",
                        lambda url, json=None, timeout=None, **k:
                        (bodies.append(json), _Resp(200, {"message":
                         {"content": '{"relevant": false}'}}))[1])
    events.extract_ollama("خبر بازار")
    assert bodies and "keep_alive" in bodies[0]


# ---------------------------------------------------------------------------
# P1-3 — real wall-clock budget
# ---------------------------------------------------------------------------


class _Clock:
    """Deterministic monotonic clock advanced by the fake extractor."""

    def __init__(self, start: float = 1000.0):
        self.t = start

    def __call__(self) -> float:
        return self.t


def test_batch_cannot_exceed_the_item_cap(temp_db, monkeypatch):
    with db.session() as con:
        _seed(con, 10)
    monkeypatch.setattr(events, "extract", lambda text, backend: [])
    out = events.run_detailed("lexicon", limit=3)
    assert out["processed"] == 3
    assert out["skipped"] == 0


def test_no_new_item_starts_once_the_deadline_is_close(temp_db, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(events.time, "monotonic", clock)
    with db.session() as con:
        _seed(con, 10)

    def fake_extract(text, backend):
        clock.t += 11.0          # measured warm latency
        return []

    monkeypatch.setattr(events, "extract", fake_extract)

    # 30 s budget − 10 s write margin = 20 s of real work: one 11 s item fits,
    # the second would leave 9 s < EVENTS_MIN_ITEM_S and must not start.
    out = events.run_detailed("lexicon", limit=10, budget_s=30)

    assert out["processed"] == 1
    assert out["skipped"] == 9
    assert out["elapsed"] == 11.0


def test_remaining_time_is_rechecked_before_every_item(temp_db, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(events.time, "monotonic", clock)
    with db.session() as con:
        for i in range(10):
            con.execute(
                "INSERT INTO news_raw (channel,message_id,posted_at,text)"
                " VALUES ('sena',?, '2026-12-02T08:00:00+00:00', ?)",
                (f"m{i}", f"نماد فولاد در بورس متوقف شد شماره {i}"))
    seen_at = []

    def fake_extract(text, backend):
        seen_at.append(events._bounded(30.0))
        clock.t += 5.0
        return []

    monkeypatch.setattr(events, "extract", fake_extract)
    events.run_detailed("lexicon", limit=10, budget_s=40)

    # Each successive item sees a strictly smaller remaining allowance.
    assert len(seen_at) >= 3
    assert seen_at == sorted(seen_at, reverse=True)
    assert seen_at[-1] < seen_at[0]


def test_write_margin_is_reserved(temp_db, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(events.time, "monotonic", clock)
    with db.session() as con:
        _seed(con, 10)

    def fake_extract(text, backend):
        clock.t += 11.0
        return []

    monkeypatch.setattr(events, "extract", fake_extract)
    out = events.run_detailed("lexicon", limit=10, budget_s=25)

    # deadline = start + 25 − 10 = +15; one item (11 s) fits, a second does not.
    assert out["processed"] == 1
    assert clock.t <= 1000.0 + 25.0 - events.EVENTS_WRITE_MARGIN_S + 1e-6


def test_request_timeout_is_clamped_to_the_remaining_budget(monkeypatch):
    monkeypatch.setattr(events.time, "monotonic", lambda: 1000.0)
    events._BUDGET["deadline"] = 1000.0 + 5.0
    assert events._bounded(30.0) == pytest.approx(5.0)
    assert events._bounded(90.0) == pytest.approx(5.0)
    events._BUDGET["deadline"] = 1000.0 + 500.0
    assert events._bounded(30.0) == 30.0     # never above the hard cap
    events._BUDGET["deadline"] = None
    assert events._bounded(90.0) == 90.0     # no budget → constant applies


def test_deadline_is_cleared_after_the_batch(temp_db, monkeypatch):
    with db.session() as con:
        _seed(con, 1)
    monkeypatch.setattr(events, "extract", lambda text, backend: [])
    events.run_detailed("lexicon", limit=1, budget_s=60)
    assert events._BUDGET["deadline"] is None


def test_budget_that_is_already_spent_processes_nothing(temp_db, monkeypatch):
    called = []
    monkeypatch.setattr(events, "extract",
                        lambda text, backend: called.append(1) or [])
    with db.session() as con:
        _seed(con, 5)
    out = events.run_detailed("lexicon", limit=5, budget_s=5)
    assert out["processed"] == 0
    assert out["skipped"] == 5
    assert called == []


def test_news_tick_does_not_run_under_the_engine_lock(monkeypatch):
    observed = {}

    def fake_trading(llm_client=None, at=None):
        return {"entered": [], "exited": [], "rejected": 0, "scorer": None,
                "freshness": None}

    def fake_tick(force: bool = False):
        observed["locked"] = engine._lock.locked()
        return {"fetched": 0, "events": 0, "skipped": True}

    monkeypatch.setattr(engine, "_cycle_trading", fake_trading)
    monkeypatch.setattr(engine, "news_tick", fake_tick)

    result = engine.cycle(verbose=False)

    assert observed["locked"] is False
    assert engine._lock.locked() is False
    assert result["news"]["skipped"] is True


def test_news_failure_does_not_abort_the_trading_cycle(monkeypatch):
    """News runs after trading now, so a news crash must not surface at all."""
    monkeypatch.setattr(engine, "_state", dict(engine._state))

    def boom(force: bool = False):
        raise RuntimeError("news boom")

    monkeypatch.setattr(engine, "news_tick", boom)
    monkeypatch.setattr(engine, "_cycle_trading",
                        lambda llm_client=None, at=None: {
                            "entered": [{"symbol": "فولاد"}], "exited": [],
                            "rejected": 0, "scorer": "momentum",
                            "freshness": None})

    result = engine.cycle(verbose=False)

    assert result["entered"] == [{"symbol": "فولاد"}]   # trading completed
    assert result["news"]["skipped"] is True
    assert "news boom" in (engine._state["last_error"] or "")


def test_second_news_tick_is_skipped_while_one_is_running(monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    engine._state["last_news"] = None
    assert engine._news_lock.acquire(blocking=False)
    try:
        out = engine.news_tick(force=True)
    finally:
        engine._news_lock.release()
    assert out["skipped"] is True
    assert "already running" in out.get("reason", "")


def test_news_tick_passes_the_remaining_budget(temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    engine._state["last_news"] = None
    monkeypatch.setattr(engine, "runtime",
                        type("R", (), {"resolve": staticmethod(
                            lambda: {"news_backend": "auto"})}))
    from live.sources import rss, telegram_web
    monkeypatch.setattr(telegram_web, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(rss, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    seen = {}

    def fake_run(backend, limit=None, budget_s=None):
        seen.update(backend=backend, limit=limit, budget_s=budget_s)
        return {"stored": 0, "processed": 0, "skipped": 0, "failed": 0,
                "backends": {}, "fallback_reason": "", "elapsed": 0.0}

    monkeypatch.setattr(events, "run_detailed", fake_run)
    engine.news_tick(force=True)

    assert seen["limit"] == engine.EVENTS_PER_CYCLE
    assert seen["budget_s"] is not None
    assert 0 < seen["budget_s"] <= engine.NEWS_BUDGET_S
    assert engine._state["news_tick"]["skipped"] == 0


# ---------------------------------------------------------------------------
# P1-4 — failed inference is retryable, irrelevant news is final
# ---------------------------------------------------------------------------


def _seen(con):
    return {r["message_id"]: r["relevant"] for r in
            con.execute("SELECT message_id, relevant FROM news_seen")}


def test_successfully_irrelevant_headline_is_marked_processed(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: True)
    monkeypatch.setattr(events, "extract_ollama", lambda text: [])
    with db.session() as con:
        _seed(con, 1)

    out = events.run_detailed("auto", limit=5)

    assert out["processed"] == 1 and out["failed"] == 0
    with db.connect() as con:
        assert _seen(con) == {"m0": 0}


def test_successfully_relevant_headline_is_marked_processed(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: True)
    monkeypatch.setattr(events, "extract_ollama", lambda text: [{
        "event_type": "halt", "symbol": None, "symbols": [],
        "direction": "neutral", "magnitude": "large", "confidence": 0.9,
        "quote": "", "backend": "ollama", "note": ""}])
    with db.session() as con:
        _seed(con, 1)

    out = events.run_detailed("auto", limit=5)

    assert out["failed"] == 0 and out["stored"] == 1
    with db.connect() as con:
        assert _seen(con) == {"m0": 1}


def test_failed_inference_is_kept_for_retry(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=time.time(), reason="ReadTimeout")
    with db.session() as con:
        _seed(con, 1, text=NEUTRAL)

    out = events.run_detailed("auto", limit=5)

    assert out["failed"] == 1
    with db.connect() as con:
        # -1 == retry pending, NOT "processed and irrelevant".
        assert _seen(con) == {"m0": -1}


def test_failed_item_is_not_retried_immediately(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=time.time(), reason="ReadTimeout")
    with db.session() as con:
        _seed(con, 1, text=NEUTRAL)

    first = events.run_detailed("auto", limit=5)
    second = events.run_detailed("auto", limit=5)

    assert first["processed"] == 1
    # The cooldown holds it back on the very next tick.
    assert second["processed"] == 0 and second["skipped"] == 0


def test_failed_item_becomes_eligible_after_the_cooldown(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=time.time(), reason="ReadTimeout")
    with db.session() as con:
        _seed(con, 1, text=NEUTRAL)

    events.run_detailed("auto", limit=5)
    with db.session() as con:
        con.execute("UPDATE news_seen SET seen_at = datetime('now','localtime','-2 hours')")

    again = events.run_detailed("auto", limit=5)
    assert again["processed"] == 1


def test_explicit_lexicon_backend_is_never_a_failure(temp_db, monkeypatch):
    with db.session() as con:
        _seed(con, 1, text=NEUTRAL)
    out = events.run_detailed("lexicon", limit=5)
    assert out["failed"] == 0
    with db.connect() as con:
        assert _seen(con) == {"m0": 0}


def test_successful_news_events_are_not_duplicated(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: True)
    monkeypatch.setattr(events, "extract_ollama", lambda text: [{
        "event_type": "halt", "symbol": None, "symbols": [],
        "direction": "neutral", "magnitude": "large", "confidence": 0.9,
        "quote": "", "backend": "ollama", "note": ""}])
    with db.session() as con:
        _seed(con, 1)

    events.run_detailed("auto", limit=5)
    events.run_detailed("auto", limit=5)

    with db.connect() as con:
        assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_events_with_an_event_row_are_never_reprocessed(temp_db, monkeypatch):
    """Existing dedup semantics survive the retry change."""
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=time.time(), reason="ReadTimeout")
    with db.session() as con:
        _seed(con, 1, text="نماد فولاد در بورس متوقف شد")

    first = events.run_detailed("auto", limit=5)   # lexicon finds an event
    assert first["stored"] >= 1
    with db.session() as con:
        con.execute("UPDATE news_seen SET seen_at = datetime('now','localtime','-2 hours')")

    again = events.run_detailed("auto", limit=5)
    assert again["processed"] == 0     # e.id IS NULL no longer matches


def test_model_link_guards_reject_unit_and_generic_word():
    oil = [{"symbol": "USD", "confidence": 0.95, "reason": "دلار"}]
    car = [{"symbol": "خودرو", "confidence": 0.95, "reason": "خودرو"}]
    assert events.normalise_model_links(oil, text="قیمت نفت به ۸۸ دلار رسید") == []
    assert events.normalise_model_links(car, text="خودروهای برقی عرضه شد") == []
    ok = events.normalise_model_links(
        car, text="نماد خودرو در بورس تهران متوقف شد")
    assert ok and ok[0]["symbol"] == "خودرو"


def test_model_links_are_written_to_news_symbols(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: True)

    def fake_extract(text):
        events._TRACE["backend"] = "ollama"
        events._TRACE["reason"] = ""
        events._TRACE["links"] = [{
            "symbol": "USD", "source": "model", "confidence": 0.9,
            "phrase": "دلار آزاد", "impact": "negative"}]
        return []

    monkeypatch.setattr(events, "extract_ollama", fake_extract)
    with db.session() as con:
        _seed(con, 1, text="دلار آزاد بالا رفت")
    events.run_detailed("auto", limit=5)
    with db.connect() as con:
        rows = con.execute(
            "SELECT symbol, source, confidence, impact FROM news_symbols").fetchall()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "USD" and rows[0]["source"] == "model"
    assert rows[0]["impact"] == "negative"


def test_clean_links_removes_legacy_false_positives(temp_db):
    from live import symbols

    with db.session() as con:
        _seed(con, 3)
        con.execute(
            "INSERT INTO news_symbols (channel,message_id,symbol,source,confidence,phrase)"
            " VALUES ('sena','m0','USD','macro',0.45,'دلار'),"
            "('sena','m1','فارس','ticker_weak',0.25,'فارس'),"
            "('sena','m2','فولاد','company',0.9,'فولاد مبارکه')")
    out = symbols.clean_deterministic_links(verbose=False)
    assert out["checked"] == 3 and out["removed"] == 2
    with db.connect() as con:
        left = [r[0] for r in con.execute("SELECT symbol FROM news_symbols")]
    assert left == ["فولاد"]


def test_symbol_context_carries_sector_information():
    ctx = events.symbol_context()
    assert "فولاد: فلزات اساسی" in ctx
    assert "کاوه: فلزات اساسی" in ctx
    assert "صنعتی" in events.LINK_RULES
    assert "فولاد مبارکه" in events.LINK_EXAMPLES
