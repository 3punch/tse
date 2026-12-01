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
    monkeypatch.setenv("TSE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("TSE_AUDIT_LOG", str(tmp_path / "audit" / "audit.jsonl"))
    with TestClient(app) as c:
        yield c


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
