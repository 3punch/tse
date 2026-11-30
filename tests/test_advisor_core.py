"""Deterministic Advisor Core contract and safety tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from live import advisor, db
from live.config import NEW_SYMBOLS, RESEARCH_UNIVERSE, UNIVERSE


def _seed(tmp_path: Path) -> Path:
    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        for sym in ("فولاد", "وبملت", "فارس"):
            con.execute(
                "INSERT OR IGNORE INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                (f"code-{sym}", sym, sym))
            for i, close in enumerate((100, 101, 103, 104, 108, 110, 112), 1):
                d = f"202611{i:02d}"
                con.execute(
                    "INSERT OR IGNORE INTO bars_daily"
                    " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (f"code-{sym}", int(d), close, close + 1, close - 1, close,
                     1000 + i, (1000 + i) * close, 10))
            con.execute(
                "INSERT OR IGNORE INTO quotes"
                " (ins_code,d_even,h_even,open,high,low,close,last,ref,volume,value,"
                " trade_count,state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"code-{sym}", 20261107, 123000, 112, 114, 111, 112, 112, 110,
                 1007, 112 * 1007, 10, "normal"))
    return path


def _report(path: Path, params: dict | None = None, shadow_fn=None) -> dict:
    with db.connect(path) as con:
        return advisor.build_report(con, params or {}, shadow_fn=shadow_fn)


def test_deterministic_report_and_explanation_hash(tmp_path):
    path = _seed(tmp_path)
    p = {"universe_mode": "research", "scorer": "momentum"}
    a, b = _report(path, p), _report(path, p)
    assert a["explanation_hash"] == b["explanation_hash"]
    assert a["report_hash"] == b["report_hash"]
    assert [c["symbol"] for c in a["candidates"]] == \
           [c["symbol"] for c in b["candidates"]]


def test_parameter_change_changes_candidate_set(tmp_path):
    path = _seed(tmp_path)
    base = {"universe_mode": "research", "scorer": "momentum", "max_candidates": 1}
    wide = {**base, "max_candidates": 3}
    a, b = _report(path, base), _report(path, wide)
    assert len(a["candidates"]) == 1 and len(b["candidates"]) == 3
    assert a["explanation_hash"] != b["explanation_hash"]


def test_evidence_and_explanation_contract_complete(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert report["contract"]["paper_only"] is True
    assert report["contract"]["qwen_role"] == "shadow-only"
    for c in report["candidates"]:
        for key in ("evidence", "uncertainty", "ranking_contributions",
                    "data_quality_flags", "risk_flags", "entry_context",
                    "exit_context", "portfolio_suggestion",
                    "shadow_qwen_proposal"):
            assert key in c
        assert c["entry_context"]["status"] == "paper_review_candidate"
        assert c["shadow_qwen_proposal"]["status"] == "not_requested"


def test_data_quality_gating_and_unknown_session(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute("UPDATE quotes SET d_even = 20260101")
        con.execute("DELETE FROM bars_daily")
        for sym in ("فولاد", "وبملت", "فارس"):
            con.execute(
                "INSERT INTO bars_daily"
                " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (f"code-{sym}", 20260101, 100, 101, 99, 100, 1, 100, 1))
        con.commit()
    report = _report(path, {"universe_mode": "research", "scorer": "momentum",
                            "exclude_stale": True})
    assert not report["candidates"]
    assert all("insufficient_history" in c["data_quality_flags"]
               for c in report["excluded"])


def test_qwen_shadow_never_affects_ranking(tmp_path):
    path = _seed(tmp_path)
    params = {"universe_mode": "research", "scorer": "momentum"}
    base = _report(path, params)

    def hostile_shadow(context):
        worst = context["candidates"][-1]
        return {"status": "responded", "symbol": worst["symbol"],
                "action": "BUY", "reason": "shadow only"}

    shadowed = _report(path, params, shadow_fn=hostile_shadow)
    assert [c["symbol"] for c in shadowed["candidates"]] == \
           [c["symbol"] for c in base["candidates"]]
    assert shadowed["candidates"][-1]["shadow_qwen_proposal"]["action"] == "BUY"
    assert shadowed["candidates"][-1]["shadow_qwen_proposal"]["excluded_from_ranking"] is True


def test_paper_only_schema_and_universe_separation(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "live", "scorer": "momentum"})
    assert report["universe_size"] == len(UNIVERSE) == 34
    assert len(RESEARCH_UNIVERSE) == 20 and len(NEW_SYMBOLS) == 14
    with db.connect(path) as con:
        advisor.save_report(con, report)
        assert advisor.load_report(con, report["report_hash"])["report_hash"] == \
               report["report_hash"]
    source = (Path(__file__).parent.parent / "live" / "advisor.py").read_text(encoding="utf-8")
    assert "INSERT INTO orders" not in source
    assert "broker.buy" not in source and "broker.sell" not in source


def test_no_lookahead_future_bar_does_not_change_report(tmp_path):
    path = _seed(tmp_path)
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    with db.connect(path) as con:
        con.execute(
            "INSERT INTO bars_daily"
            " (ins_code,d_even,open,high,low,close,volume,value,trade_count)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("code-فولاد", 20261201, 9999, 9999, 9999, 9999, 1, 9999, 1))
        con.commit()
    later = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert later["explanation_hash"] == report["explanation_hash"]


def test_api_response_contract():
    from live.api import app
    with TestClient(app) as c:
        r = c.get("/api/advisor/core", params={"universe": "research",
                                               "horizon": 3,
                                               "scorer_name": "momentum"})
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] and d["contract"]["paper_only"]
    assert isinstance(d["candidates"], list) and isinstance(d["excluded"], list)
    assert "explanation_hash" in d


def test_unknown_session_is_unusable(tmp_path):
    path = _seed(tmp_path)
    with db.connect(path) as con:
        con.execute("DELETE FROM quotes")
        con.commit()
    report = _report(path, {"universe_mode": "research", "scorer": "momentum"})
    assert report["session"] == "unknown"
    assert not report["candidates"]
    assert all("unknown_session" in c["data_quality_flags"]
               for c in report["excluded"])


def test_trading_enabled_default_is_false():
    from live import strategies
    settings = strategies.load_settings()
    assert settings["trading_enabled"] is False
