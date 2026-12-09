"""Tests for the user-script/rule HTTP surface."""

from __future__ import annotations

import json
from datetime import UTC

import pytest
from fastapi.testclient import TestClient

from live.api import app
from live.rules import example


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Isolated client: no lifespan, temp DB, temp artifacts/audit, no network.

    `with TestClient(app)` used to run the real lifespan (db.init on
    live/paper.db, backfill, symbols.rebuild, engine.loop -> tsetmc.snapshot).
    Starlette runs lifespan only inside `TestClient.__enter__`, so building the
    client without `with` serves requests through the real app with no startup.

    The artifact and audit paths are resolved from the environment on every
    call (live/artifacts.py `_root()` / `_audit_path()`), so setenv is enough to
    keep writes out of reports/user_scripts/.
    """
    from live import api, db, engine, strategies
    from live.sources import tsetmc

    monkeypatch.setenv("TSE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("TSE_AUDIT_LOG", str(tmp_path / "audit" / "audit.jsonl"))
    # run() prefers a remote sandbox whenever SANDBOX_URL is set; pin it empty
    # so this test always exercises the local restricted subprocess and can
    # never turn into an HTTP call because of the ambient environment.
    monkeypatch.setenv("SANDBOX_URL", "")

    db_path = tmp_path / "paper.db"
    db.init(db_path)
    real_connect, real_session = db.connect, db.session
    # db.init/connect/session bind their DB_PATH default at import time, so the
    # module functions must be patched; changing the constant alone does nothing.
    monkeypatch.setattr(db, "init", lambda *a, **k: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(db_path))
    # 'momentum' keeps score_h3() out of /api/overview: that path rebuilds 22
    # features from final_5min/*.parquet and rewrites data/processed/.
    settings_path = tmp_path / "user_settings.json"
    settings_path.write_text(
        json.dumps({"scorer": "momentum", "quantile": 0.90}), encoding="utf-8")
    monkeypatch.setattr(strategies, "SETTINGS_PATH", settings_path)

    def _no_market(*a, **k):
        raise AssertionError("test isolation breached: live market access")

    monkeypatch.setattr(tsetmc, "snapshot", _no_market)
    engine_calls: list[tuple] = []
    monkeypatch.setattr(engine, "loop",
                        lambda *a, **k: engine_calls.append((a, k)))

    # api._score_cache is process-global; a score from another test's DB must
    # not be served here.
    api._score_cache.update(ts=0.0, df=None, name=None, threshold=None,
                            key=None)
    yield TestClient(app)          # no `with`: the real lifespan must not run
    assert engine_calls == [], "engine.loop was started by the test suite"


def dsl_payload(aid="r1", spec=None, **extra):
    content = json.dumps(spec or example(), ensure_ascii=False)
    return {"id": aid, "kind": "dsl", "fmt": "json", "name": "Test rule",
            "content": content, **extra}


def test_list_starts_empty_and_reports_example(client):
    d = client.get("/api/scripts").json()
    assert d["items"] == []
    assert d["audit_count"] == 0
    assert d["example"] == "configs/example_rule.json"


def test_validate_ok_invalid_and_forged(client):
    r = client.post("/api/scripts/validate", json=dsl_payload())
    assert r.status_code == 200 and r.json()["ok"]
    assert r.json()["rule_hash"].startswith("user-dsl-")
    assert r.json()["normalized"]["id"] == "top1_mom_gate"

    bad = dsl_payload(spec={"version": 9, "id": "x"})
    assert client.post("/api/scripts/validate", json=bad).status_code == 422

    forged = dsl_payload(verdict="BEST MEASURED")
    r = client.post("/api/scripts/validate", json=forged)
    assert r.status_code == 422
    assert "forbidden fields" in r.json()["errors"][0]


def test_save_get_list_delete(client):
    p = dsl_payload()
    saved = client.post("/api/scripts", json=p)
    assert saved.status_code == 200
    meta = saved.json()["artifact"]
    assert meta["status"] == "research" and meta["verdict"] == "UNVALIDATED"
    assert "content" not in meta

    got = client.get("/api/scripts/r1").json()
    assert got["content"] == p["content"]
    assert [x["id"] for x in client.get("/api/scripts").json()["items"]] == ["r1"]
    assert client.delete("/api/scripts/r1").json()["ok"]
    assert client.get("/api/scripts/r1").status_code == 404


@pytest.mark.realdata
def test_run_saved_dsl_appends_exactly_one_unvalidated_audit(client):
    client.post("/api/scripts", json=dsl_payload())
    r = client.post("/api/scripts/run", json={"id": "r1", "window": "1y",
                                              "preset": "settings"})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] and d["kind"] == "dsl"
    assert d["result"]["verdict"] == "UNVALIDATED"
    assert d["audit"]["status"] == "research"
    assert d["audit"]["verdict"] == "UNVALIDATED"
    assert {"cagr_vs_gold", "max_drawdown", "trades"} <= set(
        d["result"]["arm"])
    rows = client.get("/api/scripts/audit").json()["items"]
    assert len(rows) == 1


@pytest.mark.realdata
def test_run_inline_python_uses_restricted_sandbox(client):
    p = {"id": "p1", "kind": "python", "fmt": "py", "name": "Calc",
         "content": "result = data['n_symbols'] * 7"}
    r = client.post("/api/scripts/run", json=p)
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] and d["result"]["ok"]
    n = d["result"]["result"]                   # names trading on the last panel date
    assert isinstance(n, int) and 0 < n <= 140 and n % 7 == 0
    assert d["audit"]["verdict"] == "UNVALIDATED"


def test_run_rejects_unknown_id_bad_window_and_dangerous_script(client):
    assert client.post("/api/scripts/run", json={"id": "nope"}).status_code == 400
    client.post("/api/scripts", json=dsl_payload())
    bad = client.post("/api/scripts/run", json={"id": "r1", "window": "nope"})
    assert bad.status_code == 400
    malicious = {"kind": "python", "fmt": "py", "name": "x",
                 "content": "open('secret')"}
    r = client.post("/api/scripts/run", json=malicious)
    assert r.status_code == 422                   # rejected before execution
    assert any("open()" in e for e in r.json()["errors"])
    assert client.get("/api/scripts/audit").json()["items"] == []


def test_health_endpoint_is_lightweight(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "service": "web", "trading_enabled": False}


def test_explain_exposes_dsl_help_and_overview_stays_honest(client):
    d = client.get("/api/explain").json()
    assert d["dsl"]["fields"] and d["dsl"]["supported_metrics"]
    m = client.get("/api/overview").json()["meta"]
    assert "scorer_actual" in m and "scorer_declared" in m
    assert m["rule_hash"]  # unchanged audit trail
    assert m["decision_mode"] in {"llm", "heuristic"}
    assert m["llm_model"] and m["llm_rule_hash"]
    assert m["llm_available"] in {True, False, None}


def test_market_status_uses_tehran_clock():
    from datetime import datetime

    from live.api import _market_status

    # 06:30 UTC = 10:00 Tehran on a Tuesday: session is open.
    assert _market_status(datetime(2026, 12, 1, 6, 30, tzinfo=UTC)) == "open"
    # 04:30 UTC = 08:00 Tehran: closed.
    assert _market_status(datetime(2026, 12, 1, 4, 30, tzinfo=UTC)) == "closed"
    # 06:30 UTC on Thursday = 10:00 Tehran, still weekend.
    assert _market_status(datetime(2026, 12, 3, 6, 30, tzinfo=UTC)) == "closed"
