"""FastAPI router exposing Time Machine, Knowledge Graph, Codal Detective,
Excitement Radar + Bookmap, Dual-Agent Debate, Behavioral Coach, Macro/Regime
Simulator, and Safe Data Copilot.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from live import api_features as AF
from live import (
    auth,
    behavioral_coach,
    codal_detective,
    data_copilot,
    debate,
    knowledge_graph,
    macro_regime,
    radar,
    time_machine,
    user_store,
)

router = APIRouter()


def _uid(request: Request) -> str:
    return auth.current_user(request)["user_id"]


def _watchlist_for_user(uid: str) -> list[str]:
    if uid == "local":
        return AF._load_watchlist()
    blob = user_store.load_blob(uid, "watchlist", {"symbols": []})
    return [str(s).strip() for s in (blob.get("symbols") or []) if str(s).strip()]


# --- 1. Time Machine ---
@router.get("/api/time-machine/sessions/{symbol}")
def api_tm_sessions(symbol: str):
    return {"ok": True, "symbol": symbol, "sessions": time_machine.available_sessions(symbol)}


@router.post("/api/time-machine/start")
def api_tm_start(request: Request, payload: dict | None = None):
    body = payload or {}
    try:
        out = time_machine.start_session(
            _uid(request),
            symbol=body.get("symbol"),
            session_date=body.get("session_date"),
            challenge=bool(body.get("challenge", False)),
        )
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/step")
def api_tm_step(request: Request, payload: dict | None = None):
    body = payload or {}
    session_id = str(body.get("session_id") or "")
    steps = int(body.get("steps") or 1)
    try:
        out = time_machine.step_session(_uid(request), session_id, steps=steps)
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/trade")
def api_tm_trade(request: Request, payload: dict | None = None):
    body = payload or {}
    session_id = str(body.get("session_id") or "")
    try:
        out = time_machine.trade_in_session(
            _uid(request),
            session_id,
            side=str(body.get("side") or ""),
            fraction=float(body.get("fraction") or 1.0),
        )
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/reveal")
def api_tm_reveal(request: Request, payload: dict | None = None):
    session_id = str((payload or {}).get("session_id") or "")
    try:
        out = time_machine.reveal_session(_uid(request), session_id)
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


# --- 2. Knowledge Graph ---
@router.get("/api/graph/overview")
def api_graph_overview():
    return {"ok": True, **knowledge_graph.build_graph()}


@router.get("/api/graph/symbol/{symbol}")
def api_graph_symbol(symbol: str):
    return {"ok": True, **knowledge_graph.symbol_subgraph(symbol)}


@router.post("/api/graph/propagate")
def api_graph_propagate(payload: dict | None = None):
    body = payload or {}
    return knowledge_graph.propagate_news(
        text=str(body.get("text") or ""),
        source_node=body.get("source_node"),
        direction=body.get("direction"),
        max_hops=int(body.get("max_hops") or 3),
    )


# --- 3. Codal Detective ---
@router.get("/api/codal/detective")
def api_codal_detective(symbols: str | None = None, refresh: bool = False):
    syms = [s.strip() for s in (symbols or "").split(",") if s.strip()] or None
    return codal_detective.scan_codal_anomalies(syms, refresh=refresh)


@router.post("/api/codal/detective/analyze")
def api_codal_detective_analyze(payload: dict | None = None):
    body = payload or {}
    res = codal_detective.analyze_filing_text(
        str(body.get("text") or ""),
        symbol=str(body.get("symbol") or ""),
        prev_sales=body.get("prev_sales"),
        prev_cashflow=body.get("prev_cashflow"),
        prev_eps=body.get("prev_eps"),
    )
    if not res.get("ok"):
        return JSONResponse(res, status_code=422)
    return res


# --- 4 & 9. Excitement Radar & Bookmap ---
@router.get("/api/radar/excitement")
def api_radar_excitement(symbols: str | None = None):
    syms = [s.strip() for s in (symbols or "").split(",") if s.strip()] or None
    return radar.scan_excitement_radar(syms)


@router.get("/api/radar/bookmap/{symbol}")
def api_radar_bookmap(symbol: str, session_date: str | None = None):
    return radar.bookmap_heatmap(symbol, session_date=session_date)


# --- 5. Dual-Agent Debate & Pre-Mortem ---
@router.get("/api/debate/{symbol}")
def api_debate(symbol: str, use_llm: bool = False):
    return debate.build_debate(symbol, use_llm=use_llm)


@router.post("/api/journal/premortem")
def api_journal_premortem(payload: dict | None = None):
    body = payload or {}
    sym = str(body.get("symbol") or "").strip()
    if not sym:
        return JSONResponse({"ok": False, "error": "نماد را انتخاب کنید"}, status_code=422)
    return debate.premortem(
        sym,
        action=str(body.get("action") or "watch"),
        reason=str(body.get("reason") or ""),
    )


# --- 6. Personal Behavioral Coach & Ghost Trades ---
@router.get("/api/journal/coach")
def api_journal_coach(request: Request):
    uid = _uid(request)
    data = AF._jrn_load(uid)
    return behavioral_coach.analyze_behavior(data.get("entries") or [])


# --- 7 & 8. Macro Scenario Simulator, Political Risk & Market Regime ---
@router.get("/api/macro/political-risk")
def api_macro_political_risk(days: int = 90):
    return macro_regime.political_risk_index(days=max(14, min(365, days)))


@router.get("/api/macro/regime")
def api_macro_regime(lookback: int = 240):
    return macro_regime.detect_market_regime(lookback_days=max(30, min(720, lookback)))


@router.post("/api/macro/simulate")
def api_macro_simulate(request: Request, payload: dict | None = None):
    body = payload or {}
    syms = body.get("symbols")
    if isinstance(syms, str):
        syms = [s.strip() for s in syms.split(",") if s.strip()]
    elif not syms:
        watch = _watchlist_for_user(_uid(request))
        syms = watch or None
    return macro_regime.simulate_macro_scenario(
        usd_pct=float(body.get("usd_pct") or 0.0),
        gold_pct=float(body.get("gold_pct") or 0.0),
        index_pct=float(body.get("index_pct") or 0.0),
        political_shock=float(body.get("political_shock") or 0.0),
        horizon_days=int(body.get("horizon_days") or 20),
        n_sims=int(body.get("n_sims") or 600),
        symbols=syms,
    )


# --- 10. Safe Data Copilot ---
@router.post("/api/copilot/ask")
def api_copilot_ask(request: Request, payload: dict | None = None):
    body = payload or {}
    q = str(body.get("question") or "").strip()
    if not q:
        return JSONResponse({"ok": False, "error": "سؤال را وارد کنید"}, status_code=422)
    watch = _watchlist_for_user(_uid(request))
    return data_copilot.answer(
        q,
        watchlist=watch,
        use_llm=bool(body.get("use_llm", False)),
    )
