"""Phase 3C.1 — news pipeline reliability and recency.

Four confirmed P1 defects, one section each:

  P1-1  per-source failure observability (rss + telegram_web + engine state)
  P1-2  actual backend reporting, not the configured preference
  P1-3  news recency bound in the LLM decision context
  P1-4  Telegram empty-parse must trigger the RSSHub fallback

Every test uses a temporary database and mocked HTTP. No test reaches the
network, Ollama, or a production database.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import requests

from live import db, engine, events, llm_agent
from live.sources import rss, telegram_web

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _pristine_engine_state(monkeypatch):
    """Engine state is process-global; a cycle in another test file would
    otherwise leak per-source health into these assertions."""
    fresh = {k: (dict(v) if isinstance(v, dict) else v)
             for k, v in engine._state.items()}
    fresh.update(news_sources={}, news_sources_ok=0, news_sources_failed=0,
                 news_tick=None, last_news=None)
    monkeypatch.setattr(engine, "_state", fresh)


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Point every db entry point at a throwaway database."""
    path = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))
    return path


def _feed_xml(items: int) -> str:
    body = "".join(
        f"<item><title>خبر شماره {i} بورس</title>"
        f"<link>https://example.test/{i}</link>"
        f"<pubDate>Tue, 02 Dec 2026 08:0{i}:00 +0000</pubDate></item>"
        for i in range(items))
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{body}</channel></rss>'


def _feeds(*names: str) -> list[dict]:
    return [{"name": n, "url": f"https://{n}.test/rss",
             "category": "market", "enabled": True} for n in names]


class _Resp:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


# ---------------------------------------------------------------------------
# P1-1 — per-source failure observability
# ---------------------------------------------------------------------------


def test_rss_reports_each_source_status(temp_db, monkeypatch):
    """ok / empty / http_error / timeout / request_error / parse_error."""
    plan = {
        "https://ok.test/rss": lambda: _Resp(200, _feed_xml(2)),
        "https://empty.test/rss": lambda: _Resp(200, _feed_xml(0)),
        "https://http.test/rss": lambda: _Resp(503, ""),
        "https://timeout.test/rss": lambda: (_ for _ in ()).throw(
            requests.Timeout("slow")),
        "https://conn.test/rss": lambda: (_ for _ in ()).throw(
            requests.ConnectionError("refused")),
        "https://garbage.test/rss": lambda: _Resp(200, "<html>blocked</html>"),
    }
    monkeypatch.setattr(rss.requests, "get",
                        lambda url, **kw: plan[url]())

    report = rss.fetch_detailed(
        _feeds("ok", "empty", "http", "timeout", "conn", "garbage"),
        verbose=False)

    status = {s["name"]: s["status"] for s in report["sources"]}
    assert status == {
        "ok": rss.STATUS_OK,
        "empty": rss.STATUS_EMPTY,
        "http": rss.STATUS_HTTP_ERROR,
        "timeout": rss.STATUS_TIMEOUT,
        "conn": rss.STATUS_REQUEST_ERROR,
        "garbage": rss.STATUS_PARSE_ERROR,
    }
    assert report["new"] == 2
    ok = next(s for s in report["sources"] if s["name"] == "ok")
    assert ok["items"] == 2 and ok["new"] == 2


def test_one_failed_feed_does_not_stop_the_others(temp_db, monkeypatch):
    def fake_get(url, **kw):
        if "broken" in url:
            raise requests.ConnectionError("refused")
        return _Resp(200, _feed_xml(1))

    monkeypatch.setattr(rss.requests, "get", fake_get)
    report = rss.fetch_detailed(_feeds("broken", "healthy"), verbose=False)

    assert [s["status"] for s in report["sources"]] == [
        rss.STATUS_REQUEST_ERROR, rss.STATUS_OK]
    assert report["new"] == 1


def test_rss_fetch_keeps_int_return_for_compatibility(temp_db, monkeypatch):
    monkeypatch.setattr(rss.requests, "get",
                        lambda url, **kw: _Resp(200, _feed_xml(3)))
    assert rss.fetch(_feeds("a"), verbose=False) == 3
    # Second pass: the unique key makes them duplicates, still an int.
    assert rss.fetch(_feeds("a"), verbose=False) == 0


def test_engine_merges_source_health_and_keeps_last_ok(temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    engine._state["news_sources"] = {}

    engine._merge_source_health([{"sources": [
        {"name": "sena", "kind": "rss", "status": "ok", "new": 3,
         "error": None, "path": None, "fallback_reason": None},
        {"name": "entekhab", "kind": "rss", "status": "ok", "new": 0,
         "error": None, "path": None, "fallback_reason": None},
    ]}], "2026-12-02 08:00:00")
    assert engine._state["news_sources_ok"] == 2
    assert engine._state["news_sources_failed"] == 0
    assert engine._state["news_sources"]["sena"]["last_ok_at"] == \
        "2026-12-02 08:00:00"

    # A later failure must not erase the last known good timestamp.
    engine._merge_source_health([{"sources": [
        {"name": "sena", "kind": "rss", "status": "http_error", "new": 0,
         "error": "HTTP 503", "path": None, "fallback_reason": None},
    ]}], "2026-12-02 08:10:00")

    sena = engine._state["news_sources"]["sena"]
    assert sena["status"] == "http_error"
    assert sena["last_error"] == "HTTP 503"
    assert sena["last_ok_at"] == "2026-12-02 08:00:00"
    assert sena["last_attempt_at"] == "2026-12-02 08:10:00"
    assert engine._state["news_sources_failed"] == 1
    # An empty response is healthy, not a failure.
    assert engine._state["news_sources"]["entekhab"]["status"] == "ok"


def test_news_tick_records_source_health_and_backend(temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    monkeypatch.setattr(engine, "runtime",
                        type("R", (), {"resolve": staticmethod(
                            lambda: {"news_backend": "auto"})}))
    monkeypatch.setattr(telegram_web, "fetch_detailed", lambda *a, **k: {
        "new": 1, "sources": [{"name": "tsepress", "kind": "telegram_web",
                               "status": "ok", "new": 1, "error": None,
                               "path": "web", "fallback_reason": None}]})
    monkeypatch.setattr(rss, "fetch_detailed", lambda *a, **k: {
        "new": 2, "sources": [{"name": "sena", "kind": "rss", "status": "ok",
                               "new": 2, "error": None, "path": None,
                               "fallback_reason": None}]})
    monkeypatch.setattr(events, "run_detailed", lambda *a, **k: {
        "stored": 4, "processed": 10, "backends": {"lexicon": 10},
        "fallback_reason": "ollama unavailable: probe failed"})

    out = engine.news_tick(force=True)

    assert out["fetched"] == 3 and out["events"] == 4
    assert engine._state["news_sources_ok"] == 2
    assert set(engine._state["news_sources"]) == {"tsepress", "sena"}


# ---------------------------------------------------------------------------
# P1-2 — report the backend that actually ran
# ---------------------------------------------------------------------------


def test_run_detailed_reports_lexicon_when_ollama_is_down(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: False)
    events._OLLAMA_STATE.update(ok=False, ts=0.0, reason="model not resident")
    with db.session() as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('sena','m1','2026-12-02T08:00:00+00:00',"
            "'نماد فولاد در بورس متوقف شد')")

    out = events.run_detailed("auto", limit=5)

    assert out["backends"] == {"lexicon": 1}
    assert "ollama unavailable" in out["fallback_reason"]
    assert out["stored"] >= 1


def test_run_detailed_reports_ollama_when_it_works(temp_db, monkeypatch):
    monkeypatch.setattr(events, "ollama_available", lambda force=False: True)
    monkeypatch.setattr(events, "extract_ollama", lambda text: [{
        "event_type": "halt", "symbol": None, "symbols": [],
        "direction": "neutral", "magnitude": "large", "confidence": 0.9,
        "quote": "", "backend": "ollama", "note": ""}])
    with db.session() as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('sena','m2','2026-12-02T08:00:00+00:00','خبر بازار')")

    out = events.run_detailed("auto", limit=5)
    assert out["backends"] == {"ollama": 1}
    assert out["fallback_reason"] == ""


def test_engine_flags_degraded_when_auto_falls_back_to_lexicon(
        temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    monkeypatch.setattr(engine, "runtime",
                        type("R", (), {"resolve": staticmethod(
                            lambda: {"news_backend": "auto"})}))
    monkeypatch.setattr(telegram_web, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(rss, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(events, "run_detailed", lambda *a, **k: {
        "stored": 1, "processed": 3, "backends": {"lexicon": 3},
        "fallback_reason": "ollama unavailable: probe failed"})

    engine.news_tick(force=True)

    assert engine._state["news_backend_configured"] == "auto"
    assert engine._state["news_backend_actual"] == "lexicon"
    assert engine._state["news_backend_degraded"] is True
    assert engine._state["news_backend_counts"] == {"lexicon": 3}


def test_engine_does_not_flag_degraded_for_explicit_lexicon(
        temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    monkeypatch.setattr(engine, "runtime",
                        type("R", (), {"resolve": staticmethod(
                            lambda: {"news_backend": "lexicon"})}))
    monkeypatch.setattr(telegram_web, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(rss, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(events, "run_detailed", lambda *a, **k: {
        "stored": 1, "processed": 3, "backends": {"lexicon": 3},
        "fallback_reason": ""})

    engine.news_tick(force=True)

    assert engine._state["news_backend_actual"] == "lexicon"
    assert engine._state["news_backend_degraded"] is False


def test_engine_reports_none_when_nothing_was_processed(temp_db, monkeypatch):
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    monkeypatch.setattr(engine, "runtime",
                        type("R", (), {"resolve": staticmethod(
                            lambda: {"news_backend": "auto"})}))
    monkeypatch.setattr(telegram_web, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(rss, "fetch_detailed",
                        lambda *a, **k: {"new": 0, "sources": []})
    monkeypatch.setattr(events, "run_detailed", lambda *a, **k: {
        "stored": 0, "processed": 0, "backends": {}, "fallback_reason": ""})

    engine.news_tick(force=True)
    assert engine._state["news_backend_actual"] == "none"


# ---------------------------------------------------------------------------
# P1-3 — news recency bound
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def _local_wall(dt: datetime) -> str:
    """Render an instant the way SQLite's datetime('now','localtime') does."""
    return dt.astimezone(
        datetime.now().astimezone().tzinfo).strftime("%Y-%m-%d %H:%M:%S")


def _insert_event(con, *, posted_at, extracted_at, event_type="halt"):
    con.execute(
        "INSERT INTO events (extracted_at,source,channel,message_id,posted_at,"
        "text,event_type,symbol,direction,magnitude,confidence,model,raw_json,"
        "symbol_source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (extracted_at, "telegram", "sena", f"m-{event_type}-{posted_at}",
         posted_at, "خبر", event_type, None, "neutral", "large", 0.55,
         "lexicon", json.dumps({}), "lexicon"))


def _seed(con, *rows):
    for posted, extracted in rows:
        _insert_event(con, posted_at=posted, extracted_at=extracted)


def test_recent_event_is_included(temp_db):
    with db.session() as con:
        _seed(con, ("2026-12-02T08:30:00+00:00", _local_wall(NOW)))
        got = llm_agent._news_events(con, now=NOW)
    assert len(got) == 1
    assert got[0]["posted_at"] == "2026-12-02T08:30:00Z"


def test_event_exactly_at_the_boundary_is_included(temp_db):
    with db.session() as con:
        _seed(con, ("2026-12-02T03:00:00+00:00", _local_wall(NOW)))
        got = llm_agent._news_events(con, now=NOW, max_age_hours=6)
    assert len(got) == 1


def test_stale_event_is_excluded(temp_db):
    with db.session() as con:
        _seed(con,
              ("2026-12-02T02:59:59+00:00", _local_wall(NOW)),   # 6h 1s old
              ("2026-11-24T10:03:23+00:00", _local_wall(NOW)))   # 8 days old
        got = llm_agent._news_events(con, now=NOW, max_age_hours=6)
    assert got == []


def test_missing_timestamp_is_excluded(temp_db):
    with db.session() as con:
        _insert_event(con, posted_at=None, extracted_at="")
        _insert_event(con, posted_at="", extracted_at="")
        got = llm_agent._news_events(con, now=NOW)
    assert got == []


def test_invalid_timestamp_is_excluded(temp_db):
    with db.session() as con:
        _insert_event(con, posted_at="not-a-date",
                      extracted_at=_local_wall(NOW))
        got = llm_agent._news_events(con, now=NOW)
    # posted_at is unusable, so the row falls back to extracted_at, which is
    # current and therefore legitimate.
    assert len(got) == 1

    with db.session() as con:
        con.execute("DELETE FROM events")
        _insert_event(con, posted_at="not-a-date", extracted_at="not-a-date")
        got = llm_agent._news_events(con, now=NOW)
    assert got == []


def test_mixed_timezone_offsets_are_compared_as_instants(temp_db):
    """03:00Z, 06:30+03:30 and 09:00+00:00 are the same instant; text
    comparison would order them wrongly."""
    with db.session() as con:
        _seed(con,
              ("2026-12-02T03:00:00+00:00", _local_wall(NOW)),      # boundary
              ("2026-12-02T06:30:00+03:30", _local_wall(NOW)),      # == boundary
              ("2026-12-02T08:59:00Z", _local_wall(NOW)),           # fresh
              ("2026-12-02T02:59:00+03:30", _local_wall(NOW)))      # stale
        got = llm_agent._news_events(con, now=NOW, max_age_hours=6)
    stamps = [e["posted_at"] for e in got]
    assert "2026-12-02T08:59:00Z" in stamps
    assert len(got) == 3, stamps


def test_empty_result_produces_a_valid_decision_context(temp_db):
    with db.session() as con:
        got = llm_agent._news_events(con, now=NOW)
        assert got == []
        ctx = llm_agent.build_context(
            con, _scores(), "momentum",
            {"quantile": 0.9, "sleeve": 0.25, "cost_rt": 0.0125,
             "trading_enabled": False},
            {"may_decide": False, "reason": "test"}, None)
    assert ctx["news_events_untrusted"] == []
    assert ctx["candidate_count"] == 1


def _scores():
    import pandas as pd

    return pd.DataFrame([{"symbol": "فولاد", "score": 0.5, "proba": 0.5,
                          "detail": "test"}])


def test_news_limit_still_caps_at_max_news(temp_db):
    with db.session() as con:
        for i in range(20):
            _insert_event(con, event_type=f"halt{i}",
                          posted_at=f"2026-12-02T08:{i:02d}:00+00:00",
                          extracted_at=_local_wall(NOW))
        got = llm_agent._news_events(con, now=NOW)
    assert len(got) == llm_agent.MAX_NEWS


def test_overview_exposes_compact_news_health(temp_db, tmp_path, monkeypatch):
    """The health summary must reach the API, not just the internal state."""
    from live import api, strategies

    settings = tmp_path / "user_settings.json"
    settings.write_text(json.dumps({
        "decision_mode": "heuristic", "scorer": "momentum",
        "trading_enabled": False, "rebalance_sessions": 10,
        "sleeve": 0.25, "quantile": 0.90, "cost_scenario": "main",
        "news_backend": "auto", "news_min_confidence": 0.25,
    }), encoding="utf-8")
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings)
    monkeypatch.setattr(engine, "_state", dict(engine._state))
    engine._state.update(
        news_sources={"sena": {"kind": "rss", "status": "ok",
                               "last_attempt_at": "2026-12-02 08:00:00",
                               "last_ok_at": "2026-12-02 08:00:00",
                               "last_error": None, "new": 3, "path": None,
                               "fallback_reason": None}},
        news_sources_ok=1, news_sources_failed=0,
        news_backend_configured="auto", news_backend_actual="lexicon",
        news_backend_counts={"lexicon": 12},
        news_backend_reason="ollama unavailable: probe failed",
        news_backend_degraded=True)

    with db.connect() as con:
        meta = api._meta(con)

    news = meta["news"]
    assert news["backend_configured"] == "auto"
    assert news["backend_actual"] == "lexicon"
    assert news["backend_degraded"] is True
    assert news["backend_counts"] == {"lexicon": 12}
    assert news["sources_ok"] == 1
    assert news["sources"]["sena"]["last_ok_at"] == "2026-12-02 08:00:00"
    assert meta["trading_enabled"] is False


# ---------------------------------------------------------------------------
# P1-4 — Telegram empty-parse triggers the RSSHub fallback
# ---------------------------------------------------------------------------


def _tg_row(channel: str, mid: str) -> dict:
    return {"channel": channel, "message_id": f"{channel}/{mid}",
            "posted_at": "2026-12-02T08:00:00+00:00", "text": "خبر بورس"}


def test_empty_primary_parse_falls_back_to_rsshub(temp_db, monkeypatch):
    monkeypatch.setattr(telegram_web, "fetch_web", lambda ch: [])
    monkeypatch.setattr(telegram_web, "fetch_rsshub",
                        lambda ch: [_tg_row(ch, "abc123def4567890")])

    report = telegram_web.fetch_detailed(["tsepress"], verbose=False)
    src = report["sources"][0]

    assert src["status"] == telegram_web.STATUS_OK
    assert src["path"] == "rsshub"
    assert "no usable messages" in src["fallback_reason"]
    assert src["new"] == 1


def test_primary_exception_falls_back_to_rsshub(temp_db, monkeypatch):
    def boom(ch):
        raise RuntimeError("HTTP 404")

    monkeypatch.setattr(telegram_web, "fetch_web", boom)
    monkeypatch.setattr(telegram_web, "fetch_rsshub",
                        lambda ch: [_tg_row(ch, "zzz")])

    src = telegram_web.fetch_detailed(["tsepress"], verbose=False)["sources"][0]
    assert src["status"] == telegram_web.STATUS_OK
    assert src["path"] == "rsshub"
    assert "primary failed" in src["fallback_reason"]


def test_both_paths_empty_is_quiet_not_failed(temp_db, monkeypatch):
    """A genuinely quiet channel must not be reported as broken."""
    monkeypatch.setattr(telegram_web, "fetch_web", lambda ch: [])
    monkeypatch.setattr(telegram_web, "fetch_rsshub", lambda ch: [])

    src = telegram_web.fetch_detailed(["tsepress"], verbose=False)["sources"][0]
    assert src["status"] == telegram_web.STATUS_EMPTY
    assert src["status"] not in ("failed",)


def test_both_paths_failing_is_reported_as_failed(temp_db, monkeypatch):
    def boom(ch):
        raise RuntimeError("HTTP 500")

    monkeypatch.setattr(telegram_web, "fetch_web", boom)
    monkeypatch.setattr(telegram_web, "fetch_rsshub", lambda ch: [])

    src = telegram_web.fetch_detailed(["tsepress"], verbose=False)["sources"][0]
    assert src["status"] == telegram_web.STATUS_FAILED
    assert "HTTP 500" in src["error"]


def test_primary_success_does_not_call_the_fallback(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(telegram_web, "fetch_web",
                        lambda ch: [_tg_row(ch, "93038")])
    monkeypatch.setattr(telegram_web, "fetch_rsshub",
                        lambda ch: calls.append(ch) or [])

    src = telegram_web.fetch_detailed(["tsepress"], verbose=False)["sources"][0]
    assert src["path"] == "web"
    assert src["fallback_reason"] is None
    assert calls == []


def test_telegram_fetch_keeps_int_return_for_compatibility(temp_db, monkeypatch):
    monkeypatch.setattr(telegram_web, "fetch_web",
                        lambda ch: [_tg_row(ch, "1"), _tg_row(ch, "2")])
    assert telegram_web.fetch(["tsepress"], verbose=False) == 2
    assert telegram_web.fetch(["tsepress"], verbose=False) == 0
