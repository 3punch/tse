"""Deterministic Advisor Core for short-horizon paper review.

This module is deliberately separate from the research workbench and from the
paper broker. It produces an auditable candidate report from data already in
SQLite. It never places an order, never changes a position, and never lets an
LLM proposal enter the primary ranking.

Contract concepts (all versioned in `CONTRACT`):

    user_params          validated, bounded inputs
    candidate            one symbol with separate score/evidence/risk blocks
    evidence             observable facts and their source/access time
    ranking_contribution named contribution to the primary score
    data_quality_flags   missing/stale/unknown/source-hole/halt evidence
    risk_flags           tradability and cost risks
    entry_context        when/how a paper review would be considered
    exit_context         time/cost/risk review triggers, never a profit target
    portfolio_suggestion illustrative sizing, not advice
    shadow_qwen_proposal stored separately, never used for ranking
    explanation_hash     sha256 over a canonical, replayable payload
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from datetime import datetime

from live.config import COST_RT_MAIN, COST_RT_STRESS, RESEARCH_UNIVERSE, UNIVERSE

CONTRACT = {
    "version": "advisor-core-v2",
    "explanation_version": "advisor-explanation-v2",
    "paper_only": True,
    "qwen_role": "shadow-only",
    "no_profit_claim": True,
    "max_horizon_sessions": 10,
}

DEFAULT_PARAMS = {
    "universe_mode": "live",          # research | live
    "horizon_sessions": 3,            # 1..10
    "max_candidates": 5,              # 1..10
    "scorer": "h3",                   # h3 | momentum (declared, recorded)
    "cost_scenario": "main",          # main | stress
    "as_of": None,                    # optional YYYYMMDD replay date
    "min_score": 0.0,                 # primary-score floor
    "allow_halted": False,
    "exclude_stale": True,
    "risk_tolerance": "balanced",
    "min_liquidity": 0.0,
    "weights": {
        "primary": 0.65,
        "liquidity": 0.20,
        "quality": 0.15,
    },
}

_ENUMS = {
    "universe_mode": {"research", "live"},
    "scorer": {"h3", "momentum"},
    "cost_scenario": {"main", "stress"},
    "risk_tolerance": {"conservative", "balanced", "aggressive"},
}
_BOOLS = {"allow_halted", "exclude_stale"}
_INT_BOUNDS = {
    "horizon_sessions": (1, 10),
    "max_candidates": (1, 10),
}
_FLOAT_BOUNDS = {
    "min_score": (0.0, 1.0),
    "min_liquidity": (0.0, 1e18),
}
_RISK_ADJUST = {"conservative": 0.05, "balanced": 0.0, "aggressive": -0.025}
_RISK_SLEEVE = {"conservative": 0.20, "balanced": 0.30, "aggressive": 0.40}


def _canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def explanation_hash(payload: dict) -> str:
    """Hash the replayable part of a report (timestamps excluded)."""
    return hashlib.sha256(_canon(payload).encode("utf-8")).hexdigest()


def validate_params(patch: dict | None = None) -> tuple[dict, list[str]]:
    """Merge a patch over defaults. Unknown keys are rejected, never ignored."""
    out = json.loads(json.dumps(DEFAULT_PARAMS))
    errors: list[str] = []
    for key, value in (patch or {}).items():
        if key in ("weights",):
            if not isinstance(value, dict):
                errors.append("weights: must be an object")
                continue
            for wk, wv in value.items():
                if wk not in out["weights"]:
                    errors.append(f"weights.{wk}: unknown")
                elif not isinstance(wv, (int, float)) or not 0.0 <= float(wv) <= 1.0:
                    errors.append(f"weights.{wk}: must be 0..1")
                else:
                    out["weights"][wk] = float(wv)
        elif key in _ENUMS:
            if value not in _ENUMS[key]:
                errors.append(f"{key}: must be one of {sorted(_ENUMS[key])}")
            else:
                out[key] = value
        elif key in _BOOLS:
            if not isinstance(value, bool):
                errors.append(f"{key}: must be boolean")
            else:
                out[key] = value
        elif key in _INT_BOUNDS:
            lo, hi = _INT_BOUNDS[key]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                errors.append(f"{key}: must be int {lo}..{hi}")
            else:
                out[key] = value
        elif key in _FLOAT_BOUNDS:
            lo, hi = _FLOAT_BOUNDS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= float(value) <= hi:
                errors.append(f"{key}: must be number {lo}..{hi}")
            else:
                out[key] = float(value)
        elif key == "as_of":
            # Query strings and empty form inputs send "" for "no date". Treat
            # that as null instead of rejecting the whole request with 422.
            if value is None or (isinstance(value, str) and not value.strip()):
                out[key] = None
            elif str(value).isdigit():
                out[key] = int(value)
            else:
                errors.append("as_of: must be YYYYMMDD or null")
        else:
            errors.append(f"{key}: unknown parameter")
    w = out["weights"]
    total = sum(float(w[k]) for k in ("primary", "liquidity", "quality"))
    if total <= 0:
        errors.append("weights: sum must be > 0")
    return out, errors


def _universe(params: dict) -> list[str]:
    # Frozen research and live/watch universes are never mixed implicitly.
    return list(RESEARCH_UNIVERSE if params["universe_mode"] == "research" else UNIVERSE)


def _quote_rows(con: sqlite3.Connection, symbols: list[str],
                as_of: int | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for sym in symbols:
        row = con.execute(
            "SELECT q.d_even, q.h_even, q.open, q.high, q.low, q.close, q.last,"
            " q.ref, q.volume, q.value, q.trade_count, q.state, q.collected_at,"
            " i.ins_code"
            " FROM instruments i LEFT JOIN quotes q ON q.ins_code = i.ins_code"
            " WHERE i.symbol = ? AND (? IS NULL OR q.d_even <= ?)"
            " ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1",
            (sym, as_of, as_of)).fetchone()
        out[sym] = dict(row) if row else {}
    return out


def _daily_stats(con: sqlite3.Connection, symbols: list[str],
                 as_of: int | None) -> dict[str, dict]:
    out = {}
    for sym in symbols:
        rows = con.execute(
            "SELECT b.d_even, b.close, b.volume, b.value"
            " FROM bars_daily b JOIN instruments i USING(ins_code)"
            " WHERE i.symbol = ? AND (? IS NULL OR b.d_even <= ?)"
            " ORDER BY b.d_even", (sym, as_of, as_of)).fetchall()
        closes = [float(r["close"]) for r in rows if r["close"] and r["close"] > 0]
        values = [float(r["value"]) for r in rows if r["value"] and r["value"] > 0]
        out[sym] = {
            "sessions": len(closes),
            "last_close": closes[-1] if closes else None,
            "base_return": (closes[-1] / closes[-6] - 1)
                if len(closes) >= 6 and closes[-6] else None,
            "last_5_mean": (sum(closes[-5:]) / len(closes[-5:])) if closes else None,
            "value_median_20": (sorted(values[-20:])[len(values[-20:]) // 2]
                                if values else None),
            "last_session": int(rows[-1]["d_even"]) if rows else None,
        }
    return out


def _halted_state(con: sqlite3.Connection, sym: str,
                  as_of: int | None) -> tuple[bool, str]:
    """Halt check using the same tradability source as engine/broker/API."""
    from live import broker

    state, why = broker.tradability(
        con, sym, expected_session=int(as_of) if as_of else None)
    return state != broker.TRADABILITY_ALLOWED, why


def _source_holes(con: sqlite3.Connection, symbols: list[str],
                  as_of: int | None) -> set[str]:
    """Return symbols with an explicit source/coverage-hole notice."""
    out: set[str] = set()
    for sym in symbols:
        row = con.execute(
            "SELECT 1 FROM symbol_events WHERE symbol = ?"
            " AND (LOWER(COALESCE(event_type,'')) LIKE '%hole%'"
            "  OR LOWER(COALESCE(title,'')) LIKE '%hole%'"
            "  OR LOWER(COALESCE(description,'')) LIKE '%hole%')"
            " AND (? IS NULL OR gregorian IS NULL OR gregorian <= ?) LIMIT 1",
            (sym, str(as_of) if as_of else None, str(as_of) if as_of else None)
        ).fetchone()
        if row:
            out.add(sym)
    return out


_MAX_BAR_AGE_DAYS = 21


def _stale_bars(last_session: int | None, as_of: int | None) -> bool:
    """True when the bars behind a score are materially older than the report.

    The advisor's baseline return is computed from `bars_daily`, which can stop
    updating for a symbol while its quote tape stays current. Without this
    check a September momentum value was published under a December `as_of`.
    """
    if not last_session or not as_of:
        return False
    try:
        bar_day = datetime.strptime(str(last_session), "%Y%m%d").date()
        report_day = datetime.strptime(str(as_of), "%Y%m%d").date()
    except ValueError:
        return False
    return (report_day - bar_day).days > _MAX_BAR_AGE_DAYS


def _pct_ranks(values: dict[str, float | None]) -> dict[str, float]:
    present = {k: float(v) for k, v in values.items() if v is not None}
    if not present:
        return {k: 0.0 for k in values}
    ordered = sorted(present.items(), key=lambda kv: (kv[1], kv[0]))
    n = len(ordered)
    if n == 1:
        return {k: 1.0 for k in present}
    ranks = {k: i / (n - 1) for i, (k, _) in enumerate(ordered)}
    return {k: ranks.get(k, 0.0) for k in values}


def build_report(con: sqlite3.Connection, params: dict, *,
                 shadow_fn: Callable[[dict], dict] | None = None) -> dict:
    """Build a deterministic candidate report from the current database.

    `shadow_fn`, when supplied, receives a context and returns a proposal. Its
    output is attached under `shadow_qwen_proposal` and is never read again by
    this function. That inversion is what makes shadow-only testable.
    """
    p, errors = validate_params(params)
    if errors:
        raise ValueError("; ".join(errors))
    symbols = _universe(p)
    requested_as_of = p.get("as_of")
    quotes = _quote_rows(con, symbols, requested_as_of)
    quote_dates = sorted({int(q["d_even"]) for q in quotes.values() if q.get("d_even")})
    as_of = requested_as_of or (quote_dates[-1] if quote_dates else None)
    daily = _daily_stats(con, symbols, as_of)
    source_holes = _source_holes(con, symbols, as_of)
    session_known = as_of is not None and bool(quote_dates)
    session = "known" if session_known else "unknown"
    coverage_usable = session_known
    cost_rt = COST_RT_STRESS if p["cost_scenario"] == "stress" else COST_RT_MAIN
    declared_scorer = p["scorer"]
    actual_scorer = "advisor_asof_momentum_v1"
    rule_hash = f"{actual_scorer}__declared_{declared_scorer}"
    sleeve = _RISK_SLEEVE[p["risk_tolerance"]]
    score_floor = min(1.0, max(0.0, p["min_score"] + _RISK_ADJUST[p["risk_tolerance"]]))

    base_values, trend, liquidity = {}, {}, {}
    for sym in symbols:
        last = daily[sym]["last_close"]
        mean5 = daily[sym]["last_5_mean"]
        value = daily[sym]["value_median_20"]
        base_values[sym] = daily[sym]["base_return"]
        trend[sym] = (last / mean5 - 1) if last and mean5 else None
        liquidity[sym] = value
    base_rank = _pct_ranks(base_values)
    liq_rank = _pct_ranks(liquidity)

    raw: list[dict] = []
    for sym in symbols:
        q, d = quotes[sym], daily[sym]
        dq: list[str] = []
        risk: list[str] = []
        if not q.get("ins_code") or not q.get("d_even"):
            dq.append("missing_quote")
        elif as_of is not None and int(q["d_even"]) < as_of:
            risk.append("stale_quote")
            if p["exclude_stale"]:
                dq.append("stale_quote")
        if d["sessions"] < 5:
            dq.append("insufficient_history")
        halted, halt_note = _halted_state(con, sym, as_of)
        if halted:
            risk.append("halted")
            if not p["allow_halted"]:
                dq.append("halt_event")
        state = str(q.get("state") or "").lower()
        if "lock" in state or "limit" in state or "page" in state:
            risk.append("price_limit_state")
        if d["value_median_20"] is None:
            risk.append("unknown_liquidity")
        if _stale_bars(d["last_session"], as_of):
            risk.append("stale_bars")
        if cost_rt >= COST_RT_STRESS:
            risk.append("stress_cost_scenario")
        if not session_known and "unknown_session" not in dq:
            dq.append("unknown_session")
        if sym in source_holes and "source_hole" not in dq:
            dq.append("source_hole")
        if d["value_median_20"] is not None and d["value_median_20"] < p["min_liquidity"]:
            dq.append("below_min_liquidity")
        if p["risk_tolerance"] == "conservative" and "price_limit_state" in risk:
            dq.append("conservative_risk_exclusion")

        base_score = base_rank[sym]
        primary = (
            p["weights"]["primary"] * base_score
            + p["weights"]["liquidity"] * liq_rank[sym]
            + p["weights"]["quality"] * (0.0 if dq else 1.0)
        ) / max(1e-9, sum(p["weights"].values()))
        primary = round(min(1.0, max(0.0, primary)), 6)

        usable = (not dq and session_known and coverage_usable)
        if primary < score_floor:
            usable = False
        last = q.get("last")
        ref = q.get("ref")
        change = (float(last) / float(ref) - 1) if last and ref else None
        raw.append({
            "symbol": sym,
            "as_of": str(as_of) if as_of else None,
            "horizon_sessions": p["horizon_sessions"],
            "primary_score": primary,
            "rule_hash": rule_hash,
            "gate": "eligible" if usable else "excluded",
            "coverage": {"session": session_known, "usable": usable},
            "ranking_contributions": [
                {"name": "primary_model_or_baseline", "value": round(base_score, 6),
                 "weight": p["weights"]["primary"], "source": actual_scorer},
                {"name": "liquidity", "value": round(liq_rank[sym], 6),
                 "weight": p["weights"]["liquidity"], "source": "bars_daily.value_median_20"},
                {"name": "data_quality", "value": 0.0 if dq else 1.0,
                 "weight": p["weights"]["quality"], "source": "live quote + symbol_events"},
            ],
            "evidence": {
                "as_of": str(as_of) if as_of else None,
                "quote_collected_at": q.get("collected_at"),
                "last_price": last, "reference_price": ref,
                "change_pct": round(change, 6) if change is not None else None,
                "sessions": d["sessions"],
                "last_bar_session": d["last_session"],
                "value_median_20": d["value_median_20"],
                "base_rank": round(base_score, 6),
                "source": "quotes + bars_daily",
                "observed_at": str(as_of) if as_of else None,
            },
            "uncertainty": {
                "session_count": d["sessions"],
                "confidence": "low" if d["sessions"] < 20 else "medium",
                "note": "historical/paper observation; not a forecast",
                "rule_hash": rule_hash,
            },
            "data_quality_flags": sorted(set(dq)),
            "risk_flags": sorted(set(risk)),
            "entry_context": {
                "status": "paper_review_candidate" if usable else "not_usable",
                "execution": "next_session_open" if usable else None,
                "conditions": (
                    ["price limit / halt check", "cost and liquidity check",
                     f"horizon {p['horizon_sessions']} sessions"]
                    if usable else ["data quality gate failed"]),
            },
            "exit_context": {
                "horizon_sessions": p["horizon_sessions"],
                "review_triggers": ["time stop", "cost drag", "halt event", "stale data"],
                "note": "review trigger, not a profit target",
            },
            "portfolio_suggestion": {
                "illustrative_weight": None,
                "equity_sleeve": float(sleeve),
                "remainder": "gold" if sleeve < 1.0 else "none",
                "note": "illustrative only; no order is placed",
            },
            "shadow_qwen_proposal": {"status": "not_requested"},
            "halt_note": halt_note,
        })

    eligible = [r for r in raw if r["gate"] == "eligible"]
    eligible.sort(key=lambda r: (-r["primary_score"], r["symbol"]))
    candidates = eligible[:p["max_candidates"]]
    if candidates:
        weight = round(sleeve / len(candidates), 6)
        for c in candidates:
            c["portfolio_suggestion"]["illustrative_weight"] = weight

    if shadow_fn is not None:
        shadow_context = {
            "contract": CONTRACT, "as_of": str(as_of) if as_of else None,
            "session": session, "candidates": candidates,
            "params": p, "cost_rt": cost_rt,
        }
        proposal = shadow_fn(shadow_context) or {}
        proposals = proposal.get("proposals")
        if proposals is None:
            proposals = [proposal]
        shadow_proposals = []
        for item in proposals:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "").upper()
            if action and action not in {"BUY", "SELL", "HOLD"}:
                continue
            shadow_proposals.append({
                "status": str(item.get("status", "responded")),
                "symbol": item.get("symbol"),
                "action": action or None,
                "reason": item.get("reason", ""),
                "excluded_from_ranking": True,
            })
        # Only a proposal that names this symbol may be attached to it. A
        # status-only / unavailable response carries symbol=None; attaching it
        # to every candidate made each row look individually reviewed by Qwen
        # when in fact no proposal existed.
        for c in candidates:
            match = next((s for s in shadow_proposals
                          if s["symbol"] == c["symbol"]), None)
            c["shadow_qwen_proposal"] = match or {"status": "not_requested"}

    replay = {
        "contract": CONTRACT, "params": p, "as_of": str(as_of) if as_of else None,
        "session": session, "session_known": session_known,
        "coverage_usable": coverage_usable, "declared_scorer": declared_scorer,
        "actual_scorer": actual_scorer, "rule_hash": rule_hash,
        "risk_tolerance": p["risk_tolerance"],
        "min_liquidity": p["min_liquidity"], "allow_halted": p["allow_halted"],
        "universe": symbols,
        "candidates": [{
            "symbol": c["symbol"], "primary_score": c["primary_score"],
            "data_quality_flags": c["data_quality_flags"],
            "risk_flags": c["risk_flags"],
        } for c in candidates],
    }
    eh = explanation_hash(replay)
    report = {
        "ok": True,
        "session_known": session_known,
        "coverage_usable": coverage_usable,
        "rule_hash": rule_hash,
        "shadow_proposals": shadow_proposals if shadow_fn is not None else [],
        "contract": CONTRACT,
        "explanation_hash": eh,
        "report_hash": eh[:20],
        "params": p,
        "as_of": str(as_of) if as_of else None,
        "session": session,
        "universe_mode": p["universe_mode"],
        "universe_size": len(symbols),
        "declared_scorer": declared_scorer,
        "actual_scorer": actual_scorer,
        "cost_rt": cost_rt,
        "candidates": candidates,
        "excluded": [r for r in raw if r["gate"] != "eligible"],
        "warnings": [
            "Candidate review only; no order is placed.",
            "Historical and paper observations do not prove future profitability.",
            "Shadow Qwen proposals are audit-only and never affect ranking.",
        ] + (["Some candidates' momentum uses daily bars older than the report"
              " session; see stale_bars risk flags."]
             if any("stale_bars" in r["risk_flags"] for r in raw) else []),
    }
    return report


# --------------------------------------------------------------------------
# Audit persistence — append-only, replayable
# --------------------------------------------------------------------------
REPORTS_DDL = """
CREATE TABLE IF NOT EXISTS advisor_reports (
    report_hash       TEXT PRIMARY KEY,
    explanation_hash  TEXT NOT NULL,
    created_at        TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at        TEXT,
    as_of             TEXT,
    universe_mode     TEXT NOT NULL,
    scorer            TEXT NOT NULL,
    rule_hash         TEXT NOT NULL,
    params_json       TEXT NOT NULL,
    report_json       TEXT NOT NULL
);
"""
SHADOW_DDL = """
CREATE TABLE IF NOT EXISTS advisor_shadow_proposals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    report_hash  TEXT NOT NULL,
    symbol       TEXT,
    action       TEXT,
    proposal_json TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""
SHADOW_INDEX_DDL = """
CREATE INDEX IF NOT EXISTS ix_advisor_shadow_report
    ON advisor_shadow_proposals(report_hash);
"""


def ensure_schema(con: sqlite3.Connection) -> None:
    con.execute(REPORTS_DDL)
    con.execute(SHADOW_DDL)
    con.execute(SHADOW_INDEX_DDL)


def save_report(con: sqlite3.Connection, report: dict) -> dict:
    """Persist a report and its shadow proposals. Ranking is never re-read."""
    ensure_schema(con)
    con.execute(
        "INSERT OR IGNORE INTO advisor_reports"
        " (report_hash, explanation_hash, as_of, universe_mode, scorer, rule_hash,"
        " params_json, report_json)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (report["report_hash"], report["explanation_hash"], report.get("as_of"),
         report["universe_mode"], report["declared_scorer"], report["rule_hash"],
         _canon(report["params"]), _canon(report)))
    con.execute(
        "UPDATE advisor_reports SET updated_at = datetime('now','localtime')"
        " WHERE report_hash = ?", (report["report_hash"],))
    for shadow in report.get("shadow_proposals", []):
        payload = _canon(shadow)
        # Re-saving the same deterministic report must not duplicate audit rows.
        con.execute(
            "INSERT INTO advisor_shadow_proposals"
            " (report_hash, symbol, action, proposal_json)"
            " SELECT ?,?,?,? WHERE NOT EXISTS"
            " (SELECT 1 FROM advisor_shadow_proposals"
            "  WHERE report_hash = ? AND proposal_json = ?)",
            (report["report_hash"], shadow.get("symbol"), shadow.get("action"),
             payload, report["report_hash"], payload))
    con.commit()
    return {"ok": True, "report_hash": report["report_hash"],
            "explanation_hash": report["explanation_hash"]}


def load_report(con: sqlite3.Connection, report_hash: str) -> dict | None:
    ensure_schema(con)
    row = con.execute(
        "SELECT report_json FROM advisor_reports WHERE report_hash = ?",
        (report_hash,)).fetchone()
    return json.loads(row["report_json"]) if row else None
