"""Run the G1 process/audit gate for the LLM decision agent.

No network access to Ollama: all LLM responses are injected fakes. This tests
that the engine, parser, safety envelope and audit trail behave correctly.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from live import db, engine, strategies, trials
from live.config import ROOT
from live.sources import tsetmc

SYMBOL = "فولاد"
REAL_INIT, REAL_CONNECT, REAL_SESSION = db.init, db.connect, db.session


def _make_db(tmp: Path, *, trading: bool = False, position: bool = False):
    p = tmp / "paper.db"
    real_connect, real_session = REAL_CONNECT, REAL_SESSION
    with real_connect(p) as init_con:
        init_con.executescript(db.SCHEMA)
    db.init = lambda: None
    db.connect = lambda *a, **k: real_connect(p)
    db.session = lambda *a, **k: real_session(p)
    strategies.SETTINGS_PATH = tmp / "settings.json"
    strategies.save_settings({
        "decision_mode": "llm", "scorer": "momentum",
        "trading_enabled": trading, "rebalance_sessions": 1,
        "sleeve": 0.25, "quantile": 0.90,
    })
    with real_connect(p) as con:
        con.execute(
            "INSERT OR REPLACE INTO instruments (ins_code,symbol,name,last_seen) "
            "VALUES ('CODE1',?,'Foolad','2026-01-01')", (SYMBOL,))
        for d in range(20260101, 20260108):
            con.execute(
                "INSERT OR IGNORE INTO bars_daily (ins_code,d_even,open,high,low,"
                "close,ref,last_price,volume,value,trade_count) VALUES "
                "('CODE1',?,100,101,99,100,100,100,10,1000,1)", (d,))
        if position:
            con.execute(
                "INSERT INTO positions (symbol,opened_at,entry_price,qty,entry_cost) "
                "VALUES (?,'2026-01-07 12:00:00',100,1,100)", (SYMBOL,))
    tsetmc.snapshot = lambda symbols, **kw: [{
        "ins_code": "CODE1", "symbol": SYMBOL, "name": "Foolad",
        "d_even": 20260107, "h_even": 120000, "open": 100, "high": 101,
        "low": 99, "close": 100, "last": 100, "ref": 100, "volume": 10,
        "value": 1000, "trade_count": 1, "state": "normal",
    }]
    return p, real_connect


def _response(action: str, symbol: str | None, reason: str = "test reason"):
    return json.dumps({"action": action, "symbol": symbol, "reason": reason,
                       "confidence": 0.7}, ensure_ascii=False)


def main() -> None:
    report = ROOT / "reports" / "llm_agent_g1_report.md"
    scenarios = [
        ("paper_buy_veto", False, False, lambda _: _response("BUY", SYMBOL)),
        ("hold_accepted", False, False, lambda _: _response("HOLD", None)),
        ("hallucinated_symbol", False, False,
         lambda _: _response("BUY", "nomad-symbol")),
        ("invalid_json", False, False, lambda _: "not json"),
        ("client_down", False, False, lambda _: (_ for _ in ()).throw(RuntimeError("down"))),
        ("early_sell_veto", False, True, lambda _: _response("SELL", SYMBOL)),
    ]
    rows = []
    for name, trading, position, client in scenarios:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            p, connect = _make_db(Path(td), trading=trading, position=position)
            engine.news_tick = lambda force=False: {"skipped": True}
            result = engine.cycle(verbose=False, llm_client=client)
            with connect(p) as con:
                row = con.execute(
                    "SELECT action, reason, llm_event, llm_veto FROM decisions "
                    "ORDER BY id DESC LIMIT 1").fetchone()
                orders = con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
            audit = json.loads(row["llm_event"] or "{}")
            rec = {
                "scenario": name,
                "final_action": result.get("llm", {}).get("final_action"),
                "decision_action": row["action"],
                "audit_status": audit.get("status"),
                "decision_rule": audit.get("decision_rule"),
                "llm_veto": int(row["llm_veto"] or 0),
                "orders": orders,
                "reason": row["reason"],
            }
            trials.record_trial(
                "M13 G1 LLM-agent process gate",
                {"scenario": name, "trading_enabled": trading,
                 "position_open": position},
                rec, source="llm-agent", notes="fake LLM; no network")
            rows.append(rec)

    checks = [
        ("audit_complete", all(r["audit_status"] for r in rows)),
        ("no_orders", all(r["orders"] == 0 for r in rows)),
        ("fallback_works", rows[3]["decision_rule"] == "heuristic_fallback"
         and rows[4]["decision_rule"] == "heuristic_fallback"),
        ("veto_recorded", rows[0]["llm_veto"] == 1 and rows[4]["llm_veto"] == 0),
        ("hallucination_fallback", rows[2]["decision_rule"] == "heuristic_fallback"),
        ("early_sell_blocked", rows[5]["decision_action"] == "HOLD"),
    ]
    verdict = "PASS" if all(ok for _, ok in checks) else "FAIL"
    lines = ["# M13 — LLM agent G1 process gate", "",
             "Pre-registration: `configs/preregistration_llm.md`", "",
             f"**Verdict: {verdict}**", "",
             "| scenario | final | decision | audit | rule | veto | orders |",
             "|---|---|---|---|---|---:|---:|"]
    for r in rows:
        lines.append(
            f"| {r['scenario']} | {r['final_action']} | {r['decision_action']} | "
            f"{r['audit_status']} | {r['decision_rule']} | {r['llm_veto']} | {r['orders']} |")
    lines += ["", "| check | ok |", "|---|---|"]
    lines += [f"| {n} | {ok} |" for n, ok in checks]
    lines += ["", "No profitability claim. No live order path exercised."]
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(report)
    print(verdict)


if __name__ == "__main__":
    main()
