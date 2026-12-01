"""Live quotes must drive live scores; stale data must stop decisions."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from live import db, engine, scorer

FRESH_AT = datetime(2026, 12, 1, 10, 0, tzinfo=ZoneInfo("Asia/Tehran"))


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


def test_price_history_uses_latest_quote_as_today_close(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        wide = scorer._price_history(con)
        scores = scorer.score_momentum(con)
    assert 20260107 in wide.index
    assert set(wide.columns) == {"فولاد", "وبملت", "فارس"}
    assert not scores.empty


def test_price_freshness_detects_stale_session(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        stale = scorer.price_freshness(con, at=FRESH_AT)
        fresh = scorer.price_freshness(
            con, at=datetime(2026, 1, 7, 10, 0, tzinfo=ZoneInfo("Asia/Tehran")))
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


def test_api_overview_exposes_freshness():
    from fastapi.testclient import TestClient

    from live.api import app
    with TestClient(app) as c:
        d = c.get("/api/overview").json()
    f = d["meta"]["data_freshness"]
    assert "ok" in f and "expected_session" in f and "reason" in f
