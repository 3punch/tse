"""Live quotes must drive live scores; stale data must stop decisions."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from live import db, engine, scorer
from live.config import UNIVERSE

FRESH_AT = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Asia/Tehran"))
FRESH_SESSION = datetime(2026, 1, 7, 10, 0, tzinfo=ZoneInfo("Asia/Tehran"))


def _seed(tmp_path):
    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        for sym in ("فولاد", "وبملت", "فارس"):
            con.execute(
                "INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                (f"code-{sym}", sym, sym))
            for i, d in enumerate((20260101, 20260102, 20260103, 20260104,
                                   20260105, 20260106), 1):
                con.execute(
                    "INSERT INTO bars_daily"
                    " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (f"code-{sym}", d, 100 + i, 101 + i, 99 + i, 100 + i,
                     100, 10000, 1))
            con.execute(
                "INSERT INTO quotes"
                " (ins_code,d_even,h_even,open,high,low,close,last,ref,"
                " volume,value,trade_count,state)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"code-{sym}", 20260107, 120000, 106, 107, 105, 106, 106,
                 106, 100, 10600, 1, "normal"))
    return path


def _seed_universe(tmp_path, *, missing=(), bad=(), zero_volume=(),
                   suspended=(), d_even=20260107):
    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        for i, sym in enumerate(UNIVERSE):
            ins = f"code-{i}-{sym}"
            con.execute(
                "INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                (ins, sym, sym))
            if sym in missing:
                continue
            px = 0 if sym in bad else 100 + i
            vol = 0 if sym in zero_volume else 100
            state = "ممنوع-متوقف" if sym in suspended else "مجاز"
            con.execute(
                "INSERT INTO quotes"
                " (ins_code,d_even,h_even,open,high,low,close,last,ref,"
                " volume,value,trade_count,state)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ins, d_even, 120000, px, px + 1, px - 1, px, px, px,
                 vol, px * max(vol, 1), 1, state))
    return path


def test_price_history_uses_latest_quote_as_today_close(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        wide = scorer._price_history(con)
        scores = scorer.score_momentum(con)
    assert 20260107 in wide.index
    assert set(wide.columns) == {"فولاد", "وبملت", "فارس"}
    assert not scores.empty


def test_retired_symbol_does_not_leak_into_ranking(tmp_path):
    """Retired rows in `instruments` must not shift the live cross-section."""
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
            ("code-retired", "وزمین", "retired"))
        con.execute(
            "INSERT INTO quotes (ins_code,d_even,h_even,open,high,low,close,"
            "last,ref,volume,value,trade_count,state)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("code-retired", 20260107, 120000, 106, 107, 105, 106, 106, 106,
             100, 10600, 1, "مجاز"))
        con.commit()
        wide = scorer._price_history(con)
        scores = scorer.score_momentum(con)
    assert "وزمین" not in wide.columns
    assert "وزمین" not in set(scores["symbol"])


def test_price_freshness_detects_stale_session(tmp_path):
    path = _seed_universe(tmp_path)
    with db.connect(path) as con:
        stale = scorer.price_freshness(con, at=FRESH_AT)
        fresh = scorer.price_freshness(con, at=FRESH_SESSION)
    assert stale["ok"] is False
    assert stale["expected_session"] == 20261201
    assert fresh["ok"] is True
    assert fresh["latest_quote"] == 20260107


def test_engine_halts_on_stale_data(tmp_path, monkeypatch):
    path = _seed(tmp_path)
    from live import strategies
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))
    monkeypatch.setattr(strategies, "SETTINGS_PATH", tmp_path / "settings.json")
    strategies.save_settings({"trading_enabled": False})
    from live.sources import tsetmc
    monkeypatch.setattr(tsetmc, "snapshot", lambda symbols, **kw: [])

    result = engine.cycle(verbose=False, at=FRESH_AT)
    assert result["halted"] == "STALE_DATA"
    assert result["freshness"]["ok"] is False
    assert result["scorer"] is None
    with real_connect(path) as con:
        assert con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0


def test_api_overview_exposes_freshness(tmp_path, monkeypatch):
    """`/api/overview` reports freshness without booting the live platform.

    `TestClient` is deliberately used *without* its context manager. Starlette
    runs `lifespan` only on `__enter__`, and that lifespan is what called
    `db.init()` on the default database, backfilled from the research panel,
    rebuilt `news_symbols`, and started `engine.loop` — a daemon thread that
    snapshots TSETMC and writes quotes. Requests still travel through the full
    ASGI stack, so the endpoint itself is exercised for real.

    Every database access is redirected to a seeded temp file, so the response
    is computed from known rows instead of whatever the live market produced.
    """
    from fastapi.testclient import TestClient

    from live import api
    from live.sources import tsetmc

    path = _seed(tmp_path)

    real_connect, real_session = db.connect, db.session
    monkeypatch.setattr(db, "init", lambda *a, **k: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))

    # Hard guards: if anything still reaches for the market or the engine, the
    # test fails loudly instead of silently touching the production database.
    def _no_market(*a, **k):
        raise AssertionError("test isolation breached: live market access")

    monkeypatch.setattr(tsetmc, "snapshot", _no_market)

    engine_calls: list[tuple] = []
    monkeypatch.setattr(engine, "loop",
                        lambda *a, **k: engine_calls.append((a, k)))
    worker_before = api._worker

    client = TestClient(api.app)          # no `with`: lifespan must not run
    d = client.get("/api/overview").json()

    # The response still describes freshness — now from the isolated database.
    f = d["meta"]["data_freshness"]
    assert "ok" in f and "expected_session" in f and "reason" in f
    assert f["latest_quote"] == 20260107          # seeded row, not the market
    assert f["ok"] is False                       # January data is stale
    assert d["meta"]["counts"]["quotes"] == 3     # never the production rows

    # Nothing live was started or called.
    assert engine_calls == []
    assert api._worker is worker_before


def test_freshness_requires_full_universe_coverage(tmp_path):
    path = _seed_universe(tmp_path)
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is True
    assert result["expected_symbols"] == len(UNIVERSE)
    assert result["quotes_for_expected_session"] == len(UNIVERSE)
    assert result["missing_symbols"] == []


def test_freshness_rejects_one_missing_symbol(tmp_path):
    path = _seed_universe(tmp_path, missing=(UNIVERSE[0],))
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is False
    assert result["missing_symbols"] == [UNIVERSE[0]]
    assert result["quotes_for_expected_session"] == len(UNIVERSE) - 1


def test_freshness_rejects_multiple_missing_symbols(tmp_path):
    missing = (UNIVERSE[0], UNIVERSE[1], UNIVERSE[2])
    path = _seed_universe(tmp_path, missing=missing)
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is False
    assert set(result["missing_symbols"]) == set(missing)


def test_freshness_rejects_wrong_session(tmp_path):
    path = _seed_universe(tmp_path, d_even=20260106)
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is False
    assert result["latest_quote"] == 20260106
    assert result["missing_symbols"] == list(UNIVERSE)


def test_freshness_rejects_nonpositive_price(tmp_path):
    path = _seed_universe(tmp_path, bad=(UNIVERSE[0],))
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is False
    assert result["bad_price_quotes"] == 1


def test_freshness_zero_volume_quote_is_covered(tmp_path):
    path = _seed_universe(tmp_path, zero_volume=(UNIVERSE[0],))
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is True
    assert UNIVERSE[0] in result["covered_symbols"]


def test_freshness_suspended_symbol_with_valid_quote_is_covered(tmp_path):
    path = _seed_universe(tmp_path, suspended=(UNIVERSE[0],))
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is True
    assert result["suspended_symbols"] == [UNIVERSE[0]]


def test_freshness_empty_quote_set_is_unhealthy(tmp_path):
    path = _seed_universe(tmp_path, missing=tuple(UNIVERSE))
    with db.connect(path) as con:
        result = scorer.price_freshness(con, at=FRESH_SESSION)
    assert result["ok"] is False
    assert result["quotes_for_expected_session"] == 0
    assert result["latest_quote"] is None

