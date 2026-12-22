"""Tests for the research-workbench layer (live/).

The live package had no tests at all before this. These cover the parts where a
silent mistake is expensive: the audit-trail label, the settings bridge, the
symbol-link confidence tiers, and the HTTP surface.

Run: pytest tests/test_live_workbench.py -q
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from live import db, events, history, runtime, scorer, strategies, symbols

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. Audit trail — a decision must be labelled with the rule that RAN
# ---------------------------------------------------------------------------
def test_rule_hash_follows_actual_scorer():
    assert scorer.rule_hash("h3") == "h3_triple_barrier_v1"
    assert scorer.rule_hash("momentum") == "baseline_momentum_v1"
    assert scorer.rule_hash("unknown-name") == "unknown"


def test_score_reports_the_scorer_that_actually_ran(tmp_path, monkeypatch):
    """A preference for h3 must not be reported as h3 when h3 is unusable."""
    from live import db

    dbfile = tmp_path / "paper.db"
    monkeypatch.setattr(db, "DB_PATH", dbfile)
    monkeypatch.setattr(scorer, "usable", lambda: "momentum")
    db.init(dbfile)
    with db.connect(dbfile) as con:
        _, name = scorer.score(con, prefer="h3")
    assert name == "momentum"
    assert scorer.rule_hash(name) == "baseline_momentum_v1"


# ---------------------------------------------------------------------------
# 2. Settings bridge — the UI must actually reach the engine
# ---------------------------------------------------------------------------
@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    p = tmp_path / "user_settings.json"
    monkeypatch.setattr(strategies, "SETTINGS_PATH", p)
    return p


def test_config_roundtrip_and_validation(settings_file):
    saved, errs = strategies.save_settings({"quantile": 0.95, "sleeve": 0.55})
    assert errs == []
    assert saved["quantile"] == 0.95
    assert saved["sleeve"] == 0.55
    assert strategies.load_settings()["quantile"] == 0.95


def test_config_rejects_out_of_range_and_unknown(settings_file):
    _, errs = strategies.save_settings({"quantile": 9, "nope": 1})
    assert any("quantile" in e for e in errs)
    assert any("nope" in e for e in errs)
    assert strategies.load_settings()["quantile"] == 0.90


def test_config_rejects_wrong_types(settings_file):
    _, errs = strategies.save_settings({"trading_enabled": "yes",
                                        "rebalance_sessions": 2.5})
    assert len(errs) == 2


def test_resolve_reflects_saved_settings(settings_file):
    strategies.save_settings({"scorer": "momentum", "quantile": 0.75,
                              "sleeve": 0.5, "cost_scenario": "stress",
                              "rebalance_sessions": 3,
                              "news_backend": "lexicon"})
    c = runtime.resolve()
    assert c["quantile"] == 0.75
    assert c["sleeve"] == 0.5
    assert c["cost_rt"] == 0.026
    assert c["news_backend"] == "lexicon"
    assert c["rebalance_sessions"] == 3
    assert "news_min_confidence" in c["settings"]
    assert c["news_min_confidence"] == c["settings"]["news_min_confidence"]


def test_resolve_defaults_are_safe(settings_file):
    c = runtime.resolve()
    assert c["trading_enabled"] is False       # never default to trading
    assert c["cost_rt"] == 0.0125


def test_should_decide_gates_by_session_count(tmp_path, monkeypatch):
    from live import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "paper.db")
    db.init(tmp_path / "paper.db")
    with db.connect(tmp_path / "paper.db") as con:
        assert runtime.should_decide(con, "2026-01-01", 10)[0] is True
        for d in ("2026-01-01", "2026-01-02"):
            con.execute(
                "INSERT INTO decisions (decided_at,session_date,action,rule_hash) "
                "VALUES (datetime('now','localtime'),?,?,?)",
                (d, "OBSERVE", "baseline_momentum_v1"))
        ok, why = runtime.should_decide(con, "2026-01-03", 10)
        assert ok is False
        assert "rebalance gate" in why
        ok2, _ = runtime.should_decide(con, "2026-01-03", 1)
        assert ok2 is True


# ---------------------------------------------------------------------------
# 3. Symbol linking — display links must not be passed off as strict
# ---------------------------------------------------------------------------
def test_company_name_is_high_confidence():
    hits = symbols.link("فولاد مبارکه اصفهان افزایش سرمایه داد")
    assert hits[0]["symbol"] == "فولاد"
    assert hits[0]["source"] == "company"
    assert hits[0]["confidence"] >= 0.9


def test_ambiguous_ticker_without_market_context_is_weak():
    hits = symbols.link("فارس امروز بارانی بود")
    f = [h for h in hits if h["symbol"] == "فارس"]
    assert f and f[0]["source"] == "ticker_weak"
    assert f[0]["confidence"] < 0.55


def test_ticker_inside_a_longer_word_does_not_match():
    # "خودرو های" must not become the ticker خودرو: this is the boundary rule
    # that stopped 12 false شتران dateline events in the original extractor.
    assert all(h["symbol"] != "خودرو"
               for h in symbols.link("خودرو های برقی در تهران عرضه شد"))


def test_ambiguous_ticker_with_market_context_is_strict():
    hits = symbols.link("نماد خودرو در بورس تهران متوقف شد")
    f = [h for h in hits if h["symbol"] == "خودرو"]
    assert f and f[0]["confidence"] >= 0.55


def test_macro_headline_is_only_a_weak_display_link():
    # Macro words are display-only (live/symbols.py::MACRO): they may label a
    # news item, but never at the confidence the strict trading gate needs.
    hits = symbols.link("دلار در بازار آزاد بالا رفت")
    assert len(hits) == 1
    assert hits[0]["symbol"] == "USD"
    assert hits[0]["source"] == "macro"
    assert hits[0]["confidence"] < 0.55


def test_best_confidence_wins_per_symbol():
    hits = symbols.link("نماد فولاد مبارکه اصفهان در بورس بسته شد")
    f = [h for h in hits if h["symbol"] == "فولاد"]
    assert len(f) == 1
    assert f[0]["source"] == "company"


# ---------------------------------------------------------------------------
# 4. Strategy registry — every entry carries a verdict, no fake "live" entries
# ---------------------------------------------------------------------------
def test_catalogue_is_complete_and_honest():
    c = strategies.catalogue()
    assert c["counts"]["total"] == len(c["strategies"])
    for s in c["strategies"]:
        assert s["evidence"]["verdict"], s["id"]
        assert s["evidence"]["source"], s["id"]
        assert s["rule_hash"], s["id"]
    assert c["counts"]["profitable"] == 1
    assert c["counts"]["research"] > 0


def test_research_strategies_are_not_selectable():
    for s in strategies.catalogue()["strategies"]:
        if s["status"] == "research":
            assert s["params"] == [] or all(
                p in strategies.TUNABLES for p in s["params"])


def test_multiple_testing_context_is_surfaced():
    ctx = strategies.RESEARCH_CONTEXT
    assert ctx["expected_max_sharpe_by_chance"] < ctx["gold_sharpe"]
    assert ctx["strategies_tested_total"] >= 20


# ---------------------------------------------------------------------------
# 5. Post-audit fixes — every test here is hermetic (temp DB / temp parquet).
#    db.connect() binds its DB_PATH default at import time, so monkeypatching
#    the module constant does NOT redirect it; pass explicit paths instead.
# ---------------------------------------------------------------------------
@pytest.fixture
def mini_panel(tmp_path):
    """A tiny panel with 2 symbols and 3 sessions, shaped like panel_v2."""
    p = tmp_path / "mini.parquet"
    rows = []
    for sym in ("فولاد", "کگل"):
        for i, d in enumerate(("2024-01-01", "2024-01-02", "2024-01-03")):
            rows.append({"session_date": d, "symbol": sym,
                         "open": 100.0 + i, "high": 102.0 + i,
                         "low": 99.0 + i, "close": 101.0 + i,
                         "ref": 100.0 + i, "volume": 1000.0,
                         "value": 101000.0, "trade_count": 10.0})
    pd.DataFrame(rows).to_parquet(p, index=False)
    return p


def _temp_db(tmp_path):
    p = tmp_path / "paper.db"
    db.init(p)
    return p


def test_gate_opens_after_n_sessions(tmp_path):
    """The original bug: the gate never opened. HOLDs must not move the anchor."""
    p = _temp_db(tmp_path)
    with db.connect(p) as con:
        con.execute(
            "INSERT INTO decisions (decided_at,session_date,action,rule_hash) "
            "VALUES (datetime('now','localtime'),'2026-01-01','OBSERVE','x')")
        for i in range(2, 6):                       # 4 distinct HOLD sessions
            con.execute(
                "INSERT INTO decisions (decided_at,session_date,action,rule_hash) "
                "VALUES (datetime('now','localtime'),?,'HOLD','x')",
                (f"2026-01-0{i}",))
        # 4 HOLD sessions after the anchor + today = 5 elapsed sessions.
        ok, why = runtime.should_decide(con, "2026-01-06", 6)
        assert ok is False and "rebalance gate" in why       # 5/6 blocked
        ok2, why2 = runtime.should_decide(con, "2026-01-06", 5)
        assert ok2 is True and why2 == "cadence reached"      # 5/5 opens
        # A new HOLD must NOT become the anchor. If it did, the count would
        # reset to ~1 and every=6 would be blocked again.
        con.execute(
            "INSERT INTO decisions (decided_at,session_date,action,rule_hash) "
            "VALUES (datetime('now','localtime'),'2026-01-08','HOLD','x')")
        assert runtime.should_decide(con, "2026-01-09", 6)[0] is True


def test_backfill_fresh_db_and_idempotent(tmp_path, mini_panel):
    """Fresh DB has no instruments rows; backfill must seed them, then skip."""
    p = _temp_db(tmp_path)
    first = history.backfill(verbose=False, db_path=p, panel_path=mini_panel)
    assert first["ok"] is True
    assert first["inserted"] == 6                 # 2 symbols x 3 sessions
    assert first["missing_after"] == 0
    assert first["instruments"] >= 2             # static INS_CODES seeded
    with db.connect(p) as con:
        names = {r[0] for r in con.execute("SELECT symbol FROM instruments")}
        assert {"فولاد", "کگل"} <= names
        assert con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0] == 6

    second = history.backfill(verbose=False, db_path=p, panel_path=mini_panel)
    assert second["ok"] is True and second["skipped"] is True
    assert second["rows_after"] == first["rows_after"]

    # A partial backfill must resume, not stick on a row-count threshold.
    with db.connect(p) as con:
        con.execute("DELETE FROM bars_daily WHERE d_even = 20240103")
    third = history.backfill(verbose=False, db_path=p, panel_path=mini_panel)
    assert third["ok"] is True and third["inserted"] == 2
    with db.connect(p) as con:
        assert con.execute("SELECT COUNT(*) FROM bars_daily").fetchone()[0] == 6


def test_news_symbols_rebuild(tmp_path):
    p = _temp_db(tmp_path)
    with db.connect(p) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text) VALUES "
            "('c','m1','2026-01-01','فولاد مبارکه اصفهان افزایش سرمایه داد'),"
            "('c','m2','2026-01-02','فارس امروز بارانی بود'),"
            "('c','m3','2026-01-03','دلار بالا رفت')")
    # symbols.rebuild() uses db.connect() with its bound default; point the
    # schema-level state at our temp file by patching the connect wrapper.
    orig = symbols.db.connect
    symbols.db.connect = lambda *a, **k: orig(p)
    try:
        out = symbols.rebuild(verbose=False)
    finally:
        symbols.db.connect = orig
    assert out["headlines"] == 3
    assert out["headlines_linked"] == 3      # فولاد، فارس، و دلار (نمایشی)
    assert out["strict_links"] >= 1
    with db.connect(p) as con:
        rows = con.execute(
            "SELECT symbol, source, confidence FROM news_symbols ORDER BY confidence DESC"
        ).fetchall()
        assert any(r["symbol"] == "فولاد" and r["source"] == "company" for r in rows)
        assert any(r["symbol"] == "فارس" and r["source"] == "ticker_weak" for r in rows)


def test_events_run_symbol_source_and_safe_ollama(tmp_path, monkeypatch):
    p = _temp_db(tmp_path)
    with db.connect(p) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text) VALUES "
            "('c','m1','2026-01-01','نماد فولاد مبارکه در بورس متوقف شد')")
    # events.run() calls db.init() with no argument, and db.init's default is
    # bound at import time, so that call lands on the production live/paper.db
    # and appends to it. _temp_db() already built the schema here, so the call
    # must be a no-op. It is recorded rather than ignored: if events.run() ever
    # stops initialising, the guard below fails instead of rotting silently.
    init_calls: list[tuple] = []
    monkeypatch.setattr(db, "init", lambda *a, **k: init_calls.append((a, k)))
    # events.db IS live.db, so patching `db` covers both call sites, and
    # monkeypatch restores them even when an assertion fails — which the
    # previous manual try/finally did not.
    real_connect, real_session = db.connect, db.session
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(p))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(p))

    events.run("lexicon", limit=10)
    with db.connect(p) as con:
        rows = con.execute(
            "SELECT model, symbol_source FROM events").fetchall()
        assert rows and all(r["model"] == "lexicon" for r in rows)
        assert all(r["symbol_source"] == "lexicon" for r in rows)
    assert init_calls, "events.run() no longer calls db.init(); drop this guard"

    # Forcing ollama while it is down must degrade, not raise.
    monkeypatch.setattr(events, "ollama_available", lambda *a, **k: False)
    out = events.extract("نماد فولاد مبارکه در بورس متوقف شد", "ollama")
    assert out and all(e["backend"] == "lexicon" for e in out)


def test_headlines_for_deduplicates_events(tmp_path):
    """One headline with 3 event rows must appear once, not three times."""
    p = _temp_db(tmp_path)
    with db.connect(p) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text) VALUES "
            "('c','m1','2026-01-01','فولاد مبارکه افزایش سرمایه و مجمع داد')")
        con.execute(
            "INSERT INTO news_symbols (channel,message_id,symbol,source,confidence,phrase) "
            "VALUES ('c','m1','فولاد','company',0.9,'فولاد مبارکه')")
        for typ in ("halt", "dividend", "capital_increase"):
            con.execute(
                "INSERT INTO events (channel,message_id,text,event_type,symbol,"
                " direction,model,symbol_source) VALUES ('c','m1','x',?,?,"
                " 'neutral','lexicon','lexicon')",
                (typ, "فولاد" if typ == "halt" else "کگل"))
    with db.connect(p) as con:
        out = symbols.headlines_for(con, "فولاد", limit=40, model_only=False)
    assert len(out) == 1
    assert out[0]["event_type"] == "halt"        # same-symbol event preferred
    assert out[0]["symbol_source"] == "lexicon"


# ---------------------------------------------------------------------------
# 6. HTTP surface
#
# The old fixture was `with TestClient(app)`, which runs the real `lifespan`:
# db.init() on live/paper.db, history.backfill(), symbols.rebuild(), and a
# daemon thread running engine.loop -> tsetmc.snapshot(). A read-only endpoint
# test must do none of that. Starlette only runs lifespan inside `__enter__`
# (it schedules the lifespan task on the portal that `__enter__` creates), so a
# TestClient built *without* `with` still serves requests through the real app
# but performs no startup work. Everything the requests could still reach —
# the DB path, the settings file, the market feed, the engine — is patched.
# ---------------------------------------------------------------------------
HERMETIC_SESSIONS = (20260103, 20260104, 20260105, 20260106, 20260107)
HERMETIC_INSTRUMENTS = (
    ("IRO1FOLD0001", "فولاد", "فولاد مبارکه اصفهان"),
    ("IRO1KEGL0001", "کگل", "گل گهر"),
)
REAL_SETTINGS = ROOT / "configs" / "user_settings.json"
HERMETIC_SETTINGS = {"scorer": "momentum", "quantile": 0.90}


def _seed_hermetic_db(con) -> None:
    """Smallest dataset that still exercises the joins, the scorer and freshness."""
    for ins, sym, name in HERMETIC_INSTRUMENTS:
        con.execute(
            "INSERT INTO instruments (ins_code, symbol, name) VALUES (?,?,?)",
            (ins, sym, name))
        for i, d_even in enumerate(HERMETIC_SESSIONS):
            px = 1000.0 + 10.0 * i
            con.execute(
                "INSERT INTO bars_daily (ins_code, d_even, open, high, low,"
                " close, ref, last_price, volume, value, trade_count)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ins, d_even, px, px + 5.0, px - 5.0, px, px, px,
                 1000.0, px * 1000.0, 100.0))
        last = 1000.0 + 10.0 * (len(HERMETIC_SESSIONS) - 1)
        con.execute(
            "INSERT INTO quotes (ins_code, d_even, h_even, open, high, low,"
            " close, last, ref, volume, value, trade_count, state)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ins, HERMETIC_SESSIONS[-1], 123000, last, last + 5.0, last - 5.0,
             last, last, last, 1000.0, last * 1000.0, 100.0, "A"))
    con.execute("INSERT INTO account (id, cash, start_cash) VALUES (1,?,?)",
                (1e9, 1e9))


def _guard_market(mp, market_calls: list, engine_calls: list) -> None:
    """Turn a market call or an engine start into a loud, recorded failure.

    `tsetmc` lives at live/sources/tsetmc.py and `live/__init__.py` is empty, so
    this is the only import path; it is the same module object engine.py holds,
    which is what makes patching `snapshot` reach engine.cycle().
    """
    from live import engine
    from live.sources import tsetmc

    def _no_market(*a, **k):
        market_calls.append((a, k))
        raise AssertionError("test isolation breached: live market access")

    mp.setattr(tsetmc, "snapshot", _no_market)
    mp.setattr(engine, "loop", lambda *a, **k: engine_calls.append((a, k)))


def _reset_score_cache() -> None:
    """api._score_cache is process-global, so two clients must not share it."""
    from live import api

    api._score_cache.update(ts=0.0, df=None, name=None, threshold=None,
                            key=None)


@pytest.fixture(scope="module")
def workbench(tmp_path_factory):
    """Isolated HTTP client: temp DB, temp settings, no lifespan, no network.

    Module-scoped, so the patches are installed with an explicit MonkeyPatch()
    rather than the function-scoped `monkeypatch` fixture.
    """
    from fastapi.testclient import TestClient

    from live import api
    from live.api import app

    tmp = tmp_path_factory.mktemp("workbench")
    db_path = tmp / "paper.db"
    settings_path = tmp / "user_settings.json"
    # 'momentum' keeps score_h3() out of the HTTP tests: the h3 path rebuilds 22
    # features from final_5min/*.parquet and rewrites
    # data/processed/daily_from_bars_cache.parquet.
    settings_path.write_text(json.dumps(HERMETIC_SETTINGS), encoding="utf-8")
    db.init(db_path)
    with db.connect(db_path) as con:
        _seed_hermetic_db(con)

    mp = pytest.MonkeyPatch()
    real_init, real_connect, real_session = db.init, db.connect, db.session
    # db.connect/init/session bind their DB_PATH default at import time, so
    # patching the constant alone redirects nothing; the functions must go too.
    mp.setattr(db, "DB_PATH", db_path)
    mp.setattr(db, "init", lambda *a, **k: real_init(db_path))
    mp.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    mp.setattr(db, "session", lambda *a, **k: real_session(db_path))
    mp.setattr(strategies, "SETTINGS_PATH", settings_path)

    market_calls: list[tuple] = []
    engine_calls: list[tuple] = []
    _guard_market(mp, market_calls, engine_calls)

    _reset_score_cache()
    worker_before = api._worker
    # _startup is written only inside lifespan(), so this is a direct record of
    # whether the real startup path ran.
    startup_before = dict(api._startup)
    client = TestClient(app)        # no `with`: the real lifespan must not run
    try:
        yield SimpleNamespace(client=client, db_path=db_path,
                              settings_path=settings_path,
                              market_calls=market_calls,
                              engine_calls=engine_calls)
    finally:
        mp.undo()

    assert engine_calls == [], "engine.loop was started by the test suite"
    assert market_calls == [], "a live market-data call was attempted"
    assert api._worker is worker_before, "a worker thread was registered"
    assert api._startup == startup_before, "lifespan ran and populated _startup"


@pytest.fixture(scope="module")
def client(workbench):
    return workbench.client


@pytest.fixture
def real_client(workbench, monkeypatch):
    """Read-only client over the real paper book, for @pytest.mark.realdata.

    The module-level isolation (no lifespan, no engine, no market feed, temp
    settings) comes from `workbench`; this fixture only re-points `db.connect`
    at the real book, opened with `mode=ro` so these tests cannot append a
    quote, decision or collect_log row even by accident. It is deliberately
    function-scoped: a second module-scoped MonkeyPatch stack would fight the
    first one over the same globals, and the loser would silently decide which
    database the following tests used.
    """
    from fastapi.testclient import TestClient

    from live.api import app
    from live.config import DB_PATH as CONFIGURED_DB

    # The conftest guard allows exactly one read-only opening: live/paper.db.
    # The deployed book normally lives in runtime_db/paper.db, so honour that
    # file when it is the one the run is configured for, and fall back to the
    # guard's approved path otherwise. Either way the URI is mode=ro.
    approved = ROOT / "live" / "paper.db"
    REAL_DB = CONFIGURED_DB if CONFIGURED_DB.exists() else approved
    uri = REAL_DB.resolve().as_uri() + "?mode=ro"

    def _ro_connect(*a, **k):
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        return con

    monkeypatch.setattr(db, "connect", _ro_connect)
    _reset_score_cache()
    try:
        yield TestClient(app)       # no `with`: the real lifespan must not run
    finally:
        # Scores are cached process-wide on (scorer, quantile); a real-book
        # score must not be served to the temp-DB tests that follow.
        _reset_score_cache()


def test_endpoints_ok(client):
    for p in ("/", "/static/app.css", "/static/app.js", "/api/overview",
              "/api/strategies", "/api/config", "/api/symbols", "/api/state"):
        assert client.get(p).status_code == 200, p


def test_overview_reports_actual_scorer(client):
    m = client.get("/api/overview").json()["meta"]
    assert "scorer_actual" in m
    assert "scorer_declared" in m
    assert "trading_enabled" in m
    assert m["rule_hash"] == scorer.live_rule_hash(m["scorer_actual"])


@pytest.mark.realdata
def test_symbols_have_scores_and_history(real_client):
    s = real_client.get("/api/symbols").json()["symbols"]
    assert len(s) >= 20
    assert all("n_bars" in x for x in s)
    # Scores are a cached decoration here, not a fresh computation. The fresh
    # source is /api/analysis; this endpoint must stay fast for first paint.


@pytest.mark.realdata
def test_symbols_endpoint_never_refreshes_scores(client, monkeypatch):
    from live import api

    _reset_score_cache()

    def boom():
        raise AssertionError("/api/symbols must not rebuild the scorer")

    monkeypatch.setattr(api, "_scores", boom)
    try:
        r = client.get("/api/symbols")
        assert r.status_code == 200
        assert isinstance(r.json()["symbols"], list)
    finally:
        _reset_score_cache()


@pytest.mark.realdata
def test_symbol_detail_shape(real_client):
    d = real_client.get("/api/symbols/فولاد?candles=1500").json()
    assert d["symbol"] == "فولاد"
    assert len(d["candles"]) > 1000
    assert d["candles"][0]["date"] < d["candles"][-1]["date"]
    assert "attribution_note" in d
    assert "coverage" in d
    assert "news_strict" in d


def test_unknown_symbol_404(client):
    assert client.get("/api/symbols/ناشناس").status_code == 404
    # Positive control: the 404 is a lookup miss, not an empty database.
    assert client.get("/api/symbols/فولاد").status_code == 200


def test_config_put_validation(client, workbench):
    """A PUT must write the temp settings file and never the real one."""
    real_before = REAL_SETTINGS.read_bytes() if REAL_SETTINGS.exists() else None
    assert strategies.SETTINGS_PATH == workbench.settings_path

    r = client.put("/api/config", json={"quantile": 0.88})
    assert r.status_code == 200 and r.json()["ok"] is True
    saved = json.loads(workbench.settings_path.read_text(encoding="utf-8"))
    assert saved["quantile"] == 0.88

    r = client.put("/api/config", json={"quantile": 9})
    assert r.status_code == 422 and r.json()["ok"] is False
    # A rejected value must not be persisted and must not disturb the last
    # accepted one. (save_settings() rewrites the file even when it rejects, so
    # this asserts the value, which is the contract, not the write.)
    after = json.loads(workbench.settings_path.read_text(encoding="utf-8"))
    assert after["quantile"] == 0.88
    assert after["scorer"] == "momentum"

    real_after = REAL_SETTINGS.read_bytes() if REAL_SETTINGS.exists() else None
    assert real_after == real_before, "the real configs/user_settings.json changed"


def test_headlines_for_hides_legacy_name_links(tmp_path):
    """A company-name match must not be shown beside a real model link."""
    p = _temp_db(tmp_path)
    with db.connect(p) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text) VALUES "
            "('c','m1','2026-12-09','خبر قدیمی'),"
            "('c','m2','2026-12-10','خبر مدل')")
        con.executemany(
            "INSERT INTO news_symbols (channel,message_id,symbol,source,confidence,phrase,impact) "
            "VALUES ('c',?,'فولاد',?,?,?,?)",
            [("m1", "company", 0.9, "فولاد مبارکه", None),
             ("m2", "model", 0.85, "تأیید مدل", "negative")])
    with db.connect(p) as con:
        shown = symbols.headlines_for(con, "فولاد", limit=10)
        all_links = symbols.headlines_for(con, "فولاد", limit=10, model_only=False)
    assert [r["source"] for r in shown] == ["model"]
    assert {r["source"] for r in all_links} == {"company", "model"}
