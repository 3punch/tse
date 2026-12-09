"""Advisor Core contract, safety and replay tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from live import advisor, db, strategies
from live.config import NEW_SYMBOLS, RESEARCH_UNIVERSE, UNIVERSE

SYMBOLS = ("فولاد", "وبملت", "فارس")


def _seed(tmp_path: Path) -> Path:
    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        for sym in SYMBOLS:
            con.execute(
                "INSERT OR IGNORE INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                (f"code-{sym}", sym, sym))
            # فولاد: stronger momentum, weaker liquidity.
            # وبملت: weaker momentum, much stronger liquidity.
            base, step, value = ((100, 2, 1000) if sym == "فولاد" else
                                 (100, 1, 100000) if sym == "وبملت" else
                                 (100, 1.5, 10000))
            closes = [base + step * i for i in range(7)]
            for i, close in enumerate(closes, 1):
                d = f"202611{i:02d}"
                con.execute(
                    "INSERT OR IGNORE INTO bars_daily"
                    " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (f"code-{sym}", int(d), close, close + 1, close - 1, close,
                     100 + i, value + i, 10))
            con.execute(
                "INSERT OR IGNORE INTO quotes"
                " (ins_code,d_even,h_even,open,high,low,close,last,ref,volume,value,"
                " trade_count,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"code-{sym}", 20261107, 123000, closes[-1], closes[-1] + 1,
                 closes[-2], closes[-1], closes[-1], closes[-2], 107,
                 (value + 7) * closes[-1], 10, "مجاز"))
    return path


def _report(path: Path, params: dict | None = None, shadow_fn=None) -> dict:
    with db.connect(path) as con:
        return advisor.build_report(con, params or {}, shadow_fn=shadow_fn)


def test_deterministic_ranking_and_explanation_hash(tmp_path):
    path = _seed(tmp_path)
    p = {"universe_mode": "research", "scorer": "momentum"}
    a, b = _report(path, p), _report(path, p)
    assert a["explanation_hash"] == b["explanation_hash"]
    assert a["report_hash"] == b["report_hash"]
    assert [c["symbol"] for c in a["candidates"]] == \
           [c["symbol"] for c in b["candidates"]]
    assert "generated_at" not in a


def test_ranking_sensitivity_to_weights(tmp_path):
    path = _seed(tmp_path)
    base = {"universe_mode": "research", "scorer": "momentum",
            "weights": {"primary": 1, "liquidity": 0, "quality": 0}}
    liquid = {"universe_mode": "research", "scorer": "momentum",
              "weights": {"primary": 0, "liquidity": 1, "quality": 0}}
    a, b = _report(path, base), _report(path, liquid)
    assert next(c["symbol"] for c in a["candidates"]) == "فولاد"
    assert next(c["symbol"] for c in b["candidates"]) == "وبملت"
    assert a["explanation_hash"] != b["explanation_hash"]


def test_parameter_bounds_and_horizon_validation(tmp_path):
    _, errors = advisor.validate_params({"horizon_sessions": 0})
    assert errors and "horizon_sessions" in errors[0]
    _, errors = advisor.validate_params({"horizon_sessions": 11})
    assert errors and "horizon_sessions" in errors[0]
    p, errors = advisor.validate_params({"horizon_sessions": 10,
                                         "risk_tolerance": "aggressive",
                                         "min_liquidity": 1000,
                                         "allow_halted": True})
    assert not errors and p["horizon_sessions"] == 10
    assert p["risk_tolerance"] == "aggressive" and p["allow_halted"] is True


def test_frozen_twenty_vs_live_universe(tmp_path):
    path = _seed(tmp_path)
    r = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    l = _report(path, {"universe_mode": "live", "scorer": "momentum"})
    assert len(RESEARCH_UNIVERSE) == 20 and len(NEW_SYMBOLS) == 13
    assert len(UNIVERSE) == 33
    assert r["universe_size"] == 20 and l["universe_size"] == 33
    assert set(RESEARCH_UNIVERSE).isdisjoint(NEW_SYMBOLS)


def test_evidence_contract_is_complete(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "research", "scorer": "h3"})
    assert report["contract"]["paper_only"] is True
    assert report["contract"]["qwen_role"] == "shadow-only"
    assert report["rule_hash"] and report["actual_scorer"]
    for c in report["candidates"]:
        for key in ("primary_score", "ranking_contributions", "evidence",
                    "uncertainty", "data_quality_flags", "risk_flags",
                    "entry_context", "exit_context", "portfolio_suggestion",
                    "shadow_qwen_proposal", "rule_hash", "as_of",
                    "horizon_sessions", "coverage"):
            assert key in c
        assert c["evidence"]["source"] == "quotes + bars_daily"
        assert c["evidence"]["observed_at"] == report["as_of"]
        assert c["rule_hash"] == report["rule_hash"]
        assert c["as_of"] == report["as_of"]
        assert c["horizon_sessions"] == 3


def test_as_of_and_no_lookahead(tmp_path):
    path = _seed(tmp_path)
    before = _report(path, {"universe_mode": "research", "scorer": "momentum",
                            "as_of": 20261107})
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO bars_daily"
            " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("code-فولاد", 20261201, 9999, 9999, 9999, 9999, 1, 9999, 1))
        con.commit()
    after = _report(path, {"universe_mode": "research", "scorer": "momentum",
                           "as_of": 20261107})
    assert before["explanation_hash"] == after["explanation_hash"]


def test_unknown_session_is_unusable(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute("DELETE FROM quotes")
        con.commit()
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert report["session"] == "unknown"
    assert report["session_known"] is False
    assert report["coverage_usable"] is False
    assert not report["candidates"]
    assert all("unknown_session" in c["data_quality_flags"]
               for c in report["excluded"])
    assert all(c["coverage"]["session"] is False and
               c["coverage"]["usable"] is False for c in report["excluded"])


def test_stale_missing_and_source_hole_gating(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO symbol_events"
            " (event_id,symbol,event_type,gregorian,title,description,fetched_at)"
            " VALUES (?,?,?,?,?,?,datetime('now'))",
            ("hole-1", "فولاد", "source_hole", "20261107", "source hole", ""))
        con.commit()
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    excluded = {c["symbol"]: c for c in report["excluded"]}
    assert "source_hole" in excluded["فولاد"]["data_quality_flags"]
    assert "source_hole" not in excluded.get("وبملت", {"data_quality_flags": []})["data_quality_flags"]

    stale = _report(path, {"universe_mode": "research", "scorer": "momentum",
                           "as_of": 20261108})
    assert any("stale_quote" in c["data_quality_flags"] for c in stale["excluded"])

    with db.connect(path) as con:
        con.execute("DELETE FROM bars_daily WHERE ins_code = ?", ("code-فارس",))
        con.commit()
    missing = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert any("insufficient_history" in c["data_quality_flags"]
               for c in missing["excluded"])


def test_halted_and_allow_halted(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO symbol_events"
            " (event_id,symbol,event_type,gregorian,title,description,fetched_at)"
            " VALUES (?,?,?,?,?,?,datetime('now'))",
            ("halt-1", "فولاد", "halt", "20261107", "توقف نماد", ""))
        con.commit()
    strict = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert all(c["symbol"] != "فولاد" for c in strict["candidates"])
    allowed = _report(path, {"universe_mode": "research", "scorer": "momentum",
                             "allow_halted": True})
    f = next((c for c in allowed["candidates"] + allowed["excluded"]
              if c["symbol"] == "فولاد"), None)
    assert f is not None and "halted" in f["risk_flags"]


def test_min_liquidity_gate(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "research", "scorer": "momentum",
                            "min_liquidity": 500000})
    assert any("below_min_liquidity" in c["data_quality_flags"]
               for c in report["excluded"])


def test_qwen_shadow_never_affects_ranking_and_is_audited(tmp_path):
    path = _seed(tmp_path)
    params = {"universe_mode": "research", "scorer": "momentum"}
    base = _report(path, params)

    def hostile_shadow(context):
        worst = context["candidates"][-1]
        return {"proposals": [{"status": "responded", "symbol": worst["symbol"],
                               "action": "BUY", "reason": "shadow only"}]}

    with db.connect(path) as con:
        shadowed = advisor.build_report(con, params, shadow_fn=hostile_shadow)
        saved = advisor.save_report(con, shadowed)
        rows = con.execute(
            "SELECT symbol, action FROM advisor_shadow_proposals"
            " WHERE report_hash = ?", (saved["report_hash"],)).fetchall()
    assert [c["symbol"] for c in shadowed["candidates"]] == \
           [c["symbol"] for c in base["candidates"]]
    assert shadowed["shadow_proposals"][0]["action"] == "BUY"
    assert rows and rows[0]["action"] == "BUY"


def test_db_migration_and_replay(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        advisor.ensure_schema(con)
        cols = {r[1] for r in con.execute("PRAGMA table_info(advisor_reports)")}
    assert {"report_hash", "params_json", "as_of", "universe_mode",
            "scorer", "rule_hash", "report_json", "created_at"} <= cols
    report = _report(path, {"universe_mode": "research", "scorer": "h3"})
    with db.connect(path) as con:
        advisor.save_report(con, report)
        loaded = advisor.load_report(con, report["report_hash"])
    assert loaded["explanation_hash"] == report["explanation_hash"]
    assert loaded["params"] == report["params"]


def test_paper_only_safety_and_no_real_broker(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert report["contract"]["paper_only"] is True
    assert strategies.load_settings()["trading_enabled"] is False
    src = (Path(__file__).parent.parent / "live" / "advisor.py").read_text(encoding="utf-8")
    assert "INSERT INTO orders" not in src
    assert "broker.buy" not in src and "broker.sell" not in src
    assert "requests.post" not in src


def _run(coro):
    return asyncio.run(coro)


def test_api_contract_preview_no_write_and_save_audit(tmp_path, monkeypatch):
    from live import api
    path = _seed(tmp_path)
    original_connect = db.connect
    monkeypatch.setattr(db, "connect",
                        lambda p=None: original_connect(path if p is None else p))

    r = api.api_advisor_core("research", 3, "momentum", 5, None, False)
    body = json.loads(r.body)
    assert body["ok"] and body["contract"]["version"] == "advisor-core-v2"

    with db.connect(path) as con:
        advisor.ensure_schema(con)
        before = con.execute("SELECT COUNT(*) FROM advisor_reports").fetchone()[0]
    preview = _run(api.api_advisor_core_preview({
        "base": {"universe": "research", "scorer": "momentum"},
        "patch": {"universe": "live"},
    }))
    pbody = json.loads(preview.body)
    assert pbody["ok"] and "before" in pbody and "after" in pbody
    with db.connect(path) as con:
        after = con.execute("SELECT COUNT(*) FROM advisor_reports").fetchone()[0]
    assert after == before

    saved = _run(api.api_advisor_core_save({
        "universe": "research", "scorer": "momentum", "shadow": False}))
    sbody = json.loads(saved.body)
    assert sbody["ok"] and sbody["report_hash"]
    with db.connect(path) as con:
        assert con.execute("SELECT COUNT(*) FROM advisor_reports").fetchone()[0] == before + 1

    loaded = api.api_advisor_core_report(sbody["report_hash"])
    assert json.loads(loaded.body)["report_hash"] == sbody["report_hash"]


def test_old_advisor_endpoint_unchanged():
    from live import api
    body = json.loads(api.api_advisor().body)
    assert body["ok"] and "headline" in body and "sections" in body



def test_future_halt_event_does_not_change_report(tmp_path):
    path = _seed(tmp_path)
    before = _report(path, {"universe_mode": "research", "scorer": "momentum",
                            "as_of": 20261107})
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO symbol_events"
            " (event_id,symbol,event_type,gregorian,title,description,fetched_at)"
            " VALUES (?,?,?,?,?,?,datetime('now'))",
            ("halt-future", "فولاد", "halt", "20261201", "توقف نماد", ""))
        con.commit()
    after = _report(path, {"universe_mode": "research", "scorer": "momentum",
                           "as_of": 20261107})
    assert before["explanation_hash"] == after["explanation_hash"]


def test_stale_bars_are_flagged_not_silently_relabelled(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO quotes (ins_code,d_even,h_even,open,high,low,close,"
            "last,ref,volume,value,trade_count,state)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("code-فولاد", 20261205, 123000, 112, 113, 111, 112, 112, 112,
             107, 11200, 10, "مجاز"))
        con.commit()
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    f = next(r for r in report["candidates"] + report["excluded"]
             if r["symbol"] == "فولاد")
    assert "stale_bars" in f["risk_flags"]
    assert f["evidence"]["last_bar_session"] == 20261107
    assert any("stale_bars" in w for w in report["warnings"])


def test_status_only_shadow_is_not_attached_to_every_candidate(tmp_path):
    """An unavailable shadow response must not look like per-name review."""
    path = _seed(tmp_path)
    params = {"universe_mode": "research", "scorer": "momentum"}

    def _unavailable(context):
        return {"status": "unavailable", "proposals": [
            {"status": "unavailable", "symbol": None,
             "action": None, "reason": "model not loaded"}]}

    with db.connect(path) as con:
        report = advisor.build_report(con, params, shadow_fn=_unavailable)
    assert report["candidates"]
    assert report["shadow_proposals"]
    assert all(c["shadow_qwen_proposal"]["status"] == "not_requested"
               for c in report["candidates"])


def test_resave_does_not_duplicate_shadow_audit_rows(tmp_path):
    path = _seed(tmp_path)
    params = {"universe_mode": "research", "scorer": "momentum"}

    def _shadow(context):
        return {"proposals": [{
            "status": "responded",
            "symbol": context["candidates"][0]["symbol"],
            "action": "BUY", "reason": "shadow only"}]}

    with db.connect(path) as con:
        report = advisor.build_report(con, params, shadow_fn=_shadow)
        advisor.save_report(con, report)
        advisor.save_report(con, report)
        n = con.execute(
            "SELECT COUNT(*) FROM advisor_shadow_proposals"
            " WHERE report_hash = ?", (report["report_hash"],)).fetchone()[0]
    assert n == 1


def test_empty_as_of_is_null_not_a_validation_error():
    for value in ("", "   ", None):
        params, errors = advisor.validate_params({"as_of": value})
        assert not errors, (value, errors)
        assert params["as_of"] is None


def test_api_core_accepts_empty_as_of_and_honours_all_controls(tmp_path, monkeypatch):
    """The UI sends empty as_of plus six controls on this GET."""
    from live import api

    path = _seed(tmp_path)
    original_connect = db.connect
    monkeypatch.setattr(
        db, "connect", lambda p=None: original_connect(path if p is None else p))

    r = api.api_advisor_core(
        universe="research", horizon=5, scorer_name="momentum",
        max_candidates=2, as_of="", risk_tolerance="conservative",
        min_liquidity=100000.0, allow_halted=False)
    body = json.loads(r.body)
    assert body["ok"]
    assert body["params"]["as_of"] is None
    assert body["params"]["horizon_sessions"] == 5
    assert body["params"]["max_candidates"] == 2
    assert body["params"]["risk_tolerance"] == "conservative"
    assert body["params"]["min_liquidity"] == 100000.0
    assert all(c["horizon_sessions"] == 5 for c in body["candidates"])

    weighted = api.api_advisor_core(
        universe="research", as_of="",
        weights=json.dumps({"primary": 1, "liquidity": 0, "quality": 0}))
    wbody = json.loads(weighted.body)
    assert wbody["ok"]
    assert wbody["params"]["weights"] == {
        "primary": 1.0, "liquidity": 0.0, "quality": 0.0}

    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        api.api_advisor_core(as_of="", weights="not-json")
    assert exc.value.status_code == 422
