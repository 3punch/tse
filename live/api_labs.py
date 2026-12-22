"""FastAPI router exposing Time Machine, Knowledge Graph, Codal Detective,
Excitement Radar + Bookmap, Dual-Agent Debate, Behavioral Coach, Macro/Regime
Simulator, and Safe Data Copilot.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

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


class TmStartRequest(BaseModel):
    symbol: str | None = Field(default=None, max_length=40)
    session_date: str | None = Field(default=None, max_length=20)
    challenge: bool = False


class TmStepRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    steps: int = Field(default=1, ge=1, le=200)


class TmTradeRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    side: Literal["buy", "sell"]
    fraction: float = Field(default=1.0, gt=0.0, le=1.0)


class TmSessionIdRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class GraphPropagateRequest(BaseModel):
    text: str = Field(default="", max_length=2000)
    source_node: str | None = Field(default=None, max_length=64)
    direction: Literal["positive", "negative"] | None = None
    max_hops: int = Field(default=3, ge=1, le=5)


class CodalAnalyzeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=50_000)
    symbol: str = Field(default="", max_length=40)
    prev_sales: float | None = Field(default=None, ge=0.0)
    prev_cashflow: float | None = None
    prev_eps: float | None = None

    @field_validator("text")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("متن گزارش نمی تواند خالی باشد")
        return s


class PremortemRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)
    action: str = Field(default="watch", max_length=32)
    reason: str = Field(default="", max_length=2000)

    @field_validator("symbol")
    @classmethod
    def _strip_sym(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("نماد را انتخاب کنید")
        return s


class MacroSimulateRequest(BaseModel):
    usd_pct: float = Field(default=0.0, ge=-80.0, le=300.0)
    gold_pct: float = Field(default=0.0, ge=-80.0, le=300.0)
    index_pct: float = Field(default=0.0, ge=-80.0, le=300.0)
    political_shock: float = Field(default=0.0, ge=-50.0, le=100.0)
    horizon_days: int = Field(default=20, ge=1, le=90)
    n_sims: int = Field(default=600, ge=100, le=2000)
    symbols: list[str] | str | None = None


class CopilotAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    use_llm: bool = False

    @field_validator("question")
    @classmethod
    def _strip_q(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("سؤال را وارد کنید")
        return s


def _uid(request: Request) -> str:
    return auth.current_user(request)["user_id"]


def _rate_key(request: Request) -> str:
    uid = _uid(request)
    if uid and uid != "local":
        return f"user:{uid}"
    return f"ip:{auth.client_ip(request)}"


def _enforce_rate_limit(request: Request, bucket: str, *, limit: int, window_s: float = 60.0) -> None:
    key = _rate_key(request)
    if auth.is_rate_limited(bucket, key, limit=limit, window_s=window_s):
        raise HTTPException(
            status_code=429,
            detail="تعداد درخواست ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید",
        )
    auth.record_rate_event(bucket, key, window_s=window_s)


def _watchlist_for_user(uid: str) -> list[str]:
    if uid == "local":
        return AF._load_watchlist()
    blob = user_store.load_blob(uid, "watchlist", {"symbols": []})
    return [str(s).strip() for s in (blob.get("symbols") or []) if str(s).strip()]


# --- 1. Time Machine ---
@router.get("/api/time-machine/sessions")
def api_tm_user_sessions(request: Request):
    return {"ok": True, "sessions": time_machine.list_user_sessions(_uid(request))}


@router.get("/api/time-machine/sessions/{symbol}")
def api_tm_sessions(symbol: str):
    return {"ok": True, "symbol": symbol, "sessions": time_machine.available_sessions(symbol)}


@router.post("/api/time-machine/start")
def api_tm_start(request: Request, body: TmStartRequest | None = None):
    req = body or TmStartRequest()
    try:
        out = time_machine.start_session(
            _uid(request),
            symbol=req.symbol,
            session_date=req.session_date,
            challenge=req.challenge,
        )
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/step")
def api_tm_step(request: Request, body: TmStepRequest):
    try:
        out = time_machine.step_session(_uid(request), body.session_id, steps=body.steps)
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/trade")
def api_tm_trade(request: Request, body: TmTradeRequest):
    try:
        out = time_machine.trade_in_session(
            _uid(request),
            body.session_id,
            side=body.side,
            fraction=body.fraction,
        )
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/reveal")
def api_tm_reveal(request: Request, body: TmSessionIdRequest):
    try:
        out = time_machine.reveal_session(_uid(request), body.session_id)
        return {"ok": True, "session": out}
    except time_machine.TimeMachineError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)


@router.post("/api/time-machine/delete")
def api_tm_delete(request: Request, body: TmSessionIdRequest):
    try:
        time_machine.delete_session(_uid(request), body.session_id)
        return {"ok": True}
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
def api_graph_propagate(body: GraphPropagateRequest | None = None):
    req = body or GraphPropagateRequest()
    return knowledge_graph.propagate_news(
        text=req.text,
        source_node=req.source_node,
        direction=req.direction,
        max_hops=req.max_hops,
    )


# --- 3. Codal Detective ---
@router.get("/api/codal/detective")
def api_codal_detective(request: Request, symbols: str | None = None, refresh: bool = False):
    if refresh:
        _enforce_rate_limit(request, "codal_refresh", limit=10, window_s=60.0)
    syms = [s.strip() for s in (symbols or "").split(",") if s.strip()] or None
    return codal_detective.scan_codal_anomalies(syms, refresh=refresh)


@router.post("/api/codal/detective/analyze")
def api_codal_detective_analyze(request: Request, body: CodalAnalyzeRequest):
    _enforce_rate_limit(request, "codal_analyze", limit=30, window_s=60.0)
    res = codal_detective.analyze_filing_text(
        body.text,
        symbol=body.symbol,
        prev_sales=body.prev_sales,
        prev_cashflow=body.prev_cashflow,
        prev_eps=body.prev_eps,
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
def api_debate(request: Request, symbol: str, use_llm: bool = False):
    if use_llm:
        _enforce_rate_limit(request, "debate_llm", limit=15, window_s=60.0)
    return debate.build_debate(symbol, use_llm=use_llm)


@router.post("/api/journal/premortem")
def api_journal_premortem(request: Request, body: PremortemRequest):
    uid = _uid(request)
    jdata = AF._jrn_load(uid)
    return debate.premortem(
        body.symbol,
        action=body.action,
        reason=body.reason,
        journal_entries=jdata.get("entries") or [],
    )


# --- 6. Personal Behavioral Coach & Ghost Trades ---
@router.get("/api/journal/coach")
def api_journal_coach(request: Request):
    uid = _uid(request)
    data = AF._jrn_load(uid)
    return behavioral_coach.analyze_behavior(data.get("entries") or [])


# --- 7 & 8. Macro Scenario Simulator, Political Risk & Market Regime ---
@router.get("/api/macro/political-risk")
def api_macro_political_risk(days: int = Query(90, ge=14, le=365)):
    return macro_regime.political_risk_index(days=days)


@router.get("/api/macro/regime")
def api_macro_regime(lookback: int = Query(240, ge=30, le=720)):
    return macro_regime.detect_market_regime(lookback_days=lookback)


@router.post("/api/macro/simulate")
def api_macro_simulate(request: Request, body: MacroSimulateRequest | None = None):
    _enforce_rate_limit(request, "macro_simulate", limit=20, window_s=60.0)
    req = body or MacroSimulateRequest()
    if isinstance(req.symbols, str):
        syms: list[str] | None = [s.strip() for s in req.symbols.split(",") if s.strip()] or None
    elif req.symbols:
        syms = [str(s).strip() for s in req.symbols if str(s).strip()][:50] or None
    else:
        watch = _watchlist_for_user(_uid(request))
        syms = watch or None
    return macro_regime.simulate_macro_scenario(
        usd_pct=req.usd_pct,
        gold_pct=req.gold_pct,
        index_pct=req.index_pct,
        political_shock=req.political_shock,
        horizon_days=req.horizon_days,
        n_sims=req.n_sims,
        symbols=syms,
    )


# --- 10. Safe Data Copilot ---
@router.post("/api/copilot/ask")
def api_copilot_ask(request: Request, body: CopilotAskRequest):
    _enforce_rate_limit(request, "copilot_ask", limit=30, window_s=60.0)
    watch = _watchlist_for_user(_uid(request))
    return data_copilot.answer(
        body.question,
        watchlist=watch,
        use_llm=body.use_llm,
    )
