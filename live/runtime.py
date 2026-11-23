"""Runtime settings — the bridge between the UI and the decision engine.

Before this module existed, `/api/config` wrote `configs/user_settings.json` and
nothing read it: the engine used module-level constants imported from
`live/config.py`. Every slider in the workbench was cosmetic. That is the same
failure as a dashboard with hardcoded numbers, so it is fixed here.

`resolve()` re-reads the JSON on every cycle. No caching: a saved setting must
take effect on the next cycle without a restart, and a stale value would be
indistinguishable from the old bug.

Settings are split by what they legitimately control:

    wired into the engine   scorer, quantile, sleeve, trading_enabled,
                            cost_scenario, news_backend, rebalance_sessions
    display only            news_min_confidence (the symbol tab's filter)

`rebalance_sessions` is a *session* cadence, not a wall-clock one. It gates new
entry decisions by counting distinct session dates already in `decisions`, so it
survives a restart. It never changes the frozen 3-session label horizon.

    python -m live.runtime
"""

from __future__ import annotations

from live import events, llm_agent, strategies

DISPLAY_ONLY = {"news_min_confidence"}

COST_RT = {"main": 0.0125, "stress": 0.026}


def resolve() -> dict:
    s = strategies.load_settings()
    return {
        "settings": s,
        "decision_mode": s["decision_mode"],
        "llm_model": events.OLLAMA_MODEL,
        "llm_prompt_version": llm_agent.PROMPT_VERSION,
        "scorer": s["scorer"],
        "quantile": float(s["quantile"]),
        "sleeve": float(s["sleeve"]),
        "trading_enabled": bool(s["trading_enabled"]),
        "cost_scenario": s["cost_scenario"],
        "cost_rt": COST_RT.get(s["cost_scenario"], COST_RT["main"]),
        "news_backend": s["news_backend"],
        "news_min_confidence": float(s["news_min_confidence"]),
        "rebalance_sessions": int(s["rebalance_sessions"]),
        "display_only": sorted(DISPLAY_ONLY),
    }


def should_decide(con, today: str, every: int) -> tuple[bool, str]:
    """Session-based rebalance gate, persistent across restarts.

    Returns (may_decide, reason). A new entry decision is allowed only after
    `every` distinct session dates have elapsed since the last *entry-bearing*
    decision (BUY / OBSERVE / REJECT). HOLD rows are only session markers —
    they must not move the anchor, otherwise a gated cycle writes a HOLD, that
    HOLD becomes the newest decision, and the gate can never open.

    Exits are never gated — a risk control must not wait for a calendar.

    All state comes from `decisions`, so the gate survives a process restart.
    """
    if every <= 1:
        return True, "cadence disabled (every <= 1)"
    anchor = con.execute(
        "SELECT MAX(session_date) AS d FROM decisions "
        "WHERE action IN ('BUY','OBSERVE','REJECT')").fetchone()["d"]
    if anchor is None:
        return True, "no prior entry-bearing decisions"

    n = con.execute(
        "SELECT COUNT(DISTINCT session_date) FROM decisions WHERE session_date > ?",
        (anchor,)).fetchone()[0]
    last_any = con.execute(
        "SELECT COALESCE(MAX(session_date),'') FROM decisions").fetchone()[0]
    # `n` counts sessions already logged after the anchor. `today` adds one
    # only when it is genuinely newer than anything logged so far.
    sessions_since = n + (1 if today > str(last_any) else 0)
    if sessions_since < every:
        return False, (f"rebalance gate: {sessions_since}/{every} sessions "
                       f"since {anchor}")
    return True, "cadence reached"


if __name__ == "__main__":
    r = resolve()
    for k, v in r.items():
        print(f"  {k:<22} {v}")
