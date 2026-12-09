"""Phase 3D.1A — trading cycle must not be blocked by news inference.

Phase 3D.1 moved news out of `engine._lock` but still called `news_tick()`
synchronously *before* the trading work, so a cold model load (up to 90 s, and
up to the full 150 s news budget) delayed the decision path.

`cycle()` now runs the trading work first and performs the news tick afterwards,
outside the lock, on every exit path. These tests pin that ordering.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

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


@pytest.fixture(autouse=True)
def _isolate_state(monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    engine._state["last_news"] = None
    events._BUDGET["deadline"] = None
    yield
    events._BUDGET["deadline"] = None


def _stub_trading(result: dict | None = None):
    return lambda llm_client=None, at=None: result or {
        "entered": [], "exited": [], "rejected": 0, "scorer": "momentum",
        "freshness": None}


def _cfg() -> dict:
    return {"decision_mode": "heuristic", "scorer": "momentum", "quantile": 0.9,
            "sleeve": 0.25, "trading_enabled": False, "cost_scenario": "main",
            "rebalance_sessions": 10, "news_backend": "lexicon",
            "news_min_confidence": 0.25, "settings": {}}


# ---------------------------------------------------------------------------
# 1. Trading executes before a slow news operation
# ---------------------------------------------------------------------------


def test_trading_runs_before_news(monkeypatch):
    marks: list[str] = []
    clock: dict[str, float] = {}

    def fake_trading(llm_client=None, at=None):
        marks.append("trading_start")
        t = time.monotonic()
        time.sleep(0.05)
        marks.append("trading_end")
        clock["trading_s"] = time.monotonic() - t
        return {"entered": [], "exited": [], "rejected": 0,
                "scorer": "momentum", "freshness": None}

    def slow_news(force: bool = False):
        marks.append("news_start")
        time.sleep(0.4)
        marks.append("news_end")
        return {"fetched": 0, "events": 0, "skipped": False}

    monkeypatch.setattr(engine, "_cycle_trading", fake_trading)
    monkeypatch.setattr(engine, "news_tick", slow_news)

    t0 = time.monotonic()
    engine.cycle(verbose=False)
    total = time.monotonic() - t0

    assert marks == ["trading_start", "trading_end", "news_start", "news_end"]
    # Trading took its own ~0.05 s; the 0.4 s news job neither preceded it nor
    # inflated it. The cycle as a whole still waits for news (documented).
    assert clock["trading_s"] < 0.4
    assert total >= 0.4


def test_real_trading_path_completes_without_waiting_for_news(
        temp_db, monkeypatch):
    """Uses the real _cycle_trading body, only the externals are mocked."""
    monkeypatch.setattr(engine.runtime, "resolve", lambda: _cfg())
    monkeypatch.setattr(engine.tsetmc, "snapshot", lambda *a, **k: [])
    monkeypatch.setattr(engine.scorer, "price_freshness",
                        lambda con, at=None: {"ok": False, "reason": "stale",
                                              "expected_session": 20261202})

    started = {}

    def slow_news(force: bool = False):
        started["at"] = time.monotonic()
        # `_state["freshness"]` is written by the trading block before its
        # early return, so a non-None value proves trading already ran.
        started["freshness"] = engine._state.get("freshness")
        time.sleep(0.4)
        return {"fetched": 0, "events": 0, "skipped": False}

    monkeypatch.setattr(engine, "news_tick", slow_news)

    t0 = time.monotonic()
    result = engine.cycle(verbose=False)
    news_started_after = started["at"] - t0

    # Trading reached its freshness gate and completed BEFORE news began: the
    # cycle stamps last_cycle at the end of the trading block.
    assert result["halted"] == "STALE_DATA"
    assert started["freshness"] is not None
    assert news_started_after >= 0.0
    assert news_started_after < 0.4        # did not wait for the news sleep
    assert result["news"]["skipped"] is False


# ---------------------------------------------------------------------------
# 2. News never holds the trading lock
# ---------------------------------------------------------------------------


def test_slow_news_does_not_hold_the_engine_lock(monkeypatch):
    observed = {}

    def slow_news(force: bool = False):
        observed["locked_during_news"] = engine._lock.locked()
        time.sleep(0.2)
        observed["locked_after_sleep"] = engine._lock.locked()
        return {"fetched": 0, "events": 0, "skipped": False}

    monkeypatch.setattr(engine, "_cycle_trading", _stub_trading())
    monkeypatch.setattr(engine, "news_tick", slow_news)

    engine.cycle(verbose=False)

    assert observed["locked_during_news"] is False
    assert observed["locked_after_sleep"] is False
    assert engine._lock.locked() is False


# ---------------------------------------------------------------------------
# 3. A news failure cannot abort or delay trading
# ---------------------------------------------------------------------------


def test_news_exception_does_not_prevent_the_cycle_from_completing(monkeypatch):
    def boom(force: bool = False):
        raise RuntimeError("news boom")

    monkeypatch.setattr(engine, "_cycle_trading",
                        _stub_trading({"entered": [{"symbol": "فولاد"}],
                                       "exited": [], "rejected": 0,
                                       "scorer": "momentum",
                                       "freshness": None}))
    monkeypatch.setattr(engine, "news_tick", boom)

    result = engine.cycle(verbose=False)

    assert result["entered"] == [{"symbol": "فولاد"}]
    assert result["news"]["skipped"] is True
    assert "news boom" in (engine._state["last_error"] or "")


def test_news_exception_leaves_the_lock_free(monkeypatch):
    def boom(force: bool = False):
        raise RuntimeError("news boom")

    monkeypatch.setattr(engine, "_cycle_trading", _stub_trading())
    monkeypatch.setattr(engine, "news_tick", boom)

    engine.cycle(verbose=False)
    assert engine._lock.locked() is False


# ---------------------------------------------------------------------------
# 4. Concurrent cycles cannot overlap news jobs
# ---------------------------------------------------------------------------


def test_concurrent_cycles_do_not_overlap_news(monkeypatch):
    active = {"now": 0, "peak": 0, "runs": 0}

    def slow_body():
        active["now"] += 1
        active["runs"] += 1
        active["peak"] = max(active["peak"], active["now"])
        time.sleep(0.2)
        active["now"] -= 1
        return {"fetched": 0, "events": 0, "skipped": False}

    monkeypatch.setattr(engine, "_cycle_trading", _stub_trading())
    # Patch the inner body so the real `_news_lock` in news_tick() is exercised.
    monkeypatch.setattr(engine, "_news_tick_locked", slow_body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: engine.cycle(verbose=False), range(2)))

    assert active["peak"] == 1        # never two at once
    assert active["runs"] == 1        # the second tick was skipped


def test_news_lock_is_released_after_a_tick(monkeypatch):
    monkeypatch.setattr(engine, "_news_tick_locked",
                        lambda: {"fetched": 0, "events": 0, "skipped": False})
    engine.news_tick(force=True)
    assert engine._news_lock.acquire(blocking=False) is True
    engine._news_lock.release()


# ---------------------------------------------------------------------------
# 5. Budget and retry semantics are untouched
# ---------------------------------------------------------------------------


def test_news_budget_still_bounds_the_batch(temp_db, monkeypatch):
    with db.session() as con:
        for i in range(6):
            con.execute(
                "INSERT INTO news_raw (channel,message_id,posted_at,text)"
                " VALUES ('sena',?, '2026-12-02T08:00:00+00:00',"
                " 'هوای تهران امروز بارانی است')", (f"m{i}",))

    clock = {"t": 1000.0}
    monkeypatch.setattr(events.time, "monotonic", lambda: clock["t"])

    def fake_extract(text, backend):
        clock["t"] += 11.0
        return []

    monkeypatch.setattr(events, "extract", fake_extract)
    out = events.run_detailed("lexicon", limit=10, budget_s=30)

    assert out["processed"] == 1 and out["skipped"] == 5
    assert engine.EVENTS_PER_CYCLE == 80


def test_failed_inference_still_marks_retry_pending(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=time.time(), reason="ReadTimeout")
    with db.session() as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('sena','m0','2026-12-02T08:00:00+00:00',"
            " 'هوای تهران امروز بارانی است')")

    out = events.run_detailed("auto", limit=5)

    assert out["failed"] == 1
    with db.connect() as con:
        assert con.execute(
            "SELECT relevant FROM news_seen WHERE message_id='m0'").fetchone()[0] == -1


# ---------------------------------------------------------------------------
# 6. No unmanaged worker or thread is introduced
# ---------------------------------------------------------------------------


def test_cycle_does_not_spawn_threads(monkeypatch):
    monkeypatch.setattr(engine, "_cycle_trading", _stub_trading())
    monkeypatch.setattr(engine, "news_tick",
                        lambda force=False: {"fetched": 0, "events": 0,
                                             "skipped": False})
    before = threading.active_count()
    for _ in range(3):
        engine.cycle(verbose=False)
    assert threading.active_count() == before
