"""Hard safety envelope for the LLM decision agent.

The LLM proposes. This module disposes. Every veto is returned in an audit
structure so the decision row can explain exactly what overrode the model.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from live import broker
from live.config import UNIVERSE
from live.llm_agent import RULE_HASH


def _check(name: str, ok: bool, reason: str = "") -> dict:
    return {"name": name, "ok": bool(ok), "reason": reason}


def _veto_result(action: str, reason: str, checks: list[dict], proposal: dict,
                 audit_in: dict | None = None) -> dict:
    audit = dict(audit_in or {})
    audit.update({
        "status": "vetoed", "proposal": proposal, "final_action": action,
        "decision_rule": RULE_HASH, "checks": checks,
        "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    })
    return {"final_action": action, "vetoed": True, "reason": reason,
            "checks": checks, "audit": audit, "decision_rule": RULE_HASH}


def enforce(proposal: dict | None, context: dict, cfg: dict, *,
            halted_fn: Callable | None = None,
            tradability_fn: Callable | None = None,
            audit_in: dict | None = None) -> dict:
    """Validate an LLM proposal and return the action the engine may execute.

    ``proposal=None`` means fallback to the existing heuristic entry rule;
    no veto is recorded because no proposal existed.
    """
    checks: list[dict] = []
    if proposal is None:
        audit = dict(audit_in or {})
        audit.update({"status": audit.get("status", "unavailable"),
                      "final_action": "HEURISTIC_FALLBACK",
                      "decision_rule": "heuristic_fallback",
                      "checks": [{"name": "valid_proposal", "ok": False,
                                  "reason": "fallback to momentum rule"}]})
        return {"final_action": "HEURISTIC_FALLBACK", "vetoed": False,
                "reason": "LLM unavailable or invalid; heuristic fallback",
                "checks": audit["checks"], "audit": audit,
                "decision_rule": "heuristic_fallback"}

    action = proposal["action"]
    symbol = proposal.get("symbol")
    checks.append(_check("valid_proposal", True))
    audit = dict(audit_in or {})

    if action == "SELL" and context.get("flat"):
        checks.append(_check("open_position", False, "no position to sell"))
        return _veto_result("REJECT", "no open position", checks, proposal, audit)
    checks.append(_check("open_position", True))

    # 1. Cadence applies to entries, never to risk-reducing exits.
    if action == "BUY" and not context.get("cadence", {}).get("may_decide"):
        checks.append(_check("cadence", False,
                             context["cadence"].get("reason", "gated")))
        return _veto_result("HOLD", "cadence not reached", checks, proposal, audit)
    checks.append(_check("cadence", True))

    # 2. Flat-only entry.
    if action == "BUY" and not context.get("flat"):
        checks.append(_check("flat_only_entry", False, "position already open"))
        return _veto_result("REJECT", "already holding", checks, proposal, audit)
    checks.append(_check("flat_only_entry", True))

    # 3. HORIZON exit stays authoritative; the LLM cannot exit early.
    if action == "SELL":
        pos = context.get("open_position") or {}
        held = int(pos.get("held_sessions", 0))
        if held < int(cfg.get("horizon_sessions", 3)):
            checks.append(_check("horizon_exit", False, f"held={held}"))
            return _veto_result("HOLD", "HORIZON exit only", checks, proposal, audit)
    checks.append(_check("horizon_exit", True))

    # 4. Symbol allowlist -- exact Unicode match, no repair.
    allowed = [c["symbol"] for c in context.get("candidates", [])]
    if context.get("open_position"):
        allowed.append(context["open_position"]["symbol"])
    if action in {"BUY", "SELL"} and symbol not in allowed:
        checks.append(_check("symbol_allowlist", False, str(symbol)))
        return _veto_result("REJECT", "symbol not allowed", checks, proposal, audit)
    if action in {"BUY", "SELL"} and symbol not in UNIVERSE:
        checks.append(_check("universe", False, str(symbol)))
        return _veto_result("REJECT", "symbol outside universe", checks, proposal, audit)
    checks.append(_check("symbol_allowlist", True))

    # 5. Rank and cost gates remain hard rules, not model opinions.
    if action == "BUY":
        cand = next((c for c in context["candidates"] if c["symbol"] == symbol), None)
        if cand is None or float(cand["score"]) < float(context["threshold"]):
            checks.append(_check("rank_gate", False,
                                 f"score={cand['score'] if cand else 'n/a'}"))
            return _veto_result("REJECT", "below rank gate", checks, proposal, audit)
        if (float(context.get("cost_rt", -1)) != float(cfg.get("cost_rt", -2))
                or float(context.get("sleeve", -1)) != float(cfg.get("sleeve", -2))):
            checks.append(_check("cost_sleeve_consistency", False))
            return _veto_result("REJECT", "context/config mismatch",
                                checks, proposal, audit)
    checks.append(_check("rank_gate", True))
    checks.append(_check("cost_sleeve_consistency", True))

    # 6. Tradability check stays in the broker path as defence in depth.
    # BUY is fail-closed for HALTED and UNKNOWN. SELL preserves the existing
    # clear-halt veto so missing quote state cannot create a permanent exit lock.
    if action == "BUY" and tradability_fn is not None:
        state, why = tradability_fn(symbol)
        if state != broker.TRADABILITY_ALLOWED:
            checks.append(_check("tradability", False, f"{state}: {why}"))
            return _veto_result("REJECT", f"tradability {state}", checks,
                                proposal, audit)
        checks.append(_check("tradability", True, state))
    if action in {"BUY", "SELL"} and halted_fn is not None:
        halted, why = halted_fn(symbol)
        if halted:
            checks.append(_check("halted", False, why))
            return _veto_result("REJECT", why, checks, proposal, audit)
        checks.append(_check("halted", True))

    # 7. Paper-only: preserve the proposal in the audit but never call broker.
    if not cfg.get("trading_enabled") and action in {"BUY", "SELL"}:
        checks.append(_check("paper_only", False, "trading_enabled=false"))
        return _veto_result("OBSERVE", "paper-only mode", checks, proposal, audit)
    checks.append(_check("paper_only", True))

    audit.update({"status": "accepted", "proposal": proposal,
                  "final_action": action, "decision_rule": RULE_HASH,
                  "checks": checks,
                  "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
    return {"final_action": action, "vetoed": False, "reason": "LLM proposal accepted",
            "checks": checks, "audit": audit, "decision_rule": RULE_HASH}


__all__ = ["broker", "enforce"]
