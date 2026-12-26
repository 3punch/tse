"""Read-only HTTP view of per-headline symbol impact reasoning."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from live import auth, db, display_text, news_impact as NI, news_impact_auto as AUTO

router = APIRouter()


@router.get("/api/news/impacts")
def api_news_impacts(symbol: str | None = None,
                     channel: str | None = None,
                     message_id: str | None = None,
                     limit: int = 100):
    con = db.connect()
    try:
        NI.init(con)
        where, args = ["1=1"], []
        if symbol:
            where.append("ni.symbol = ?")
            args.append(symbol)
        if channel:
            where.append("ni.channel = ?")
            args.append(channel)
        if message_id:
            where.append("ni.message_id = ?")
            args.append(message_id)
        rows = con.execute(
            "SELECT ni.channel, ni.message_id, ni.symbol, ni.direction,"
            " ni.magnitude, ni.confidence, ni.reason, ni.analysis, ni.model,"
            " ni.created_at, n.posted_at, n.text"
            " FROM news_impact ni"
            " JOIN news_raw n ON n.channel=ni.channel"
            " AND n.message_id=ni.message_id"
            " WHERE " + " AND ".join(where) +
            " ORDER BY n.posted_at DESC, ni.confidence DESC LIMIT ?",
            (*args, max(1, min(int(limit), 500)))).fetchall()
    finally:
        con.close()
    items = []
    for r in rows:
        d = dict(r)
        d["text"] = (d.get("text") or "")[:500]
        display_text.clean_fields(d, "text", "reason", "analysis")
        items.append(d)
    return JSONResponse({
        "ok": True,
        "items": items,
        "notice": ("متن تحلیل، برداشت مدل از خبر است؛ نه توصیهٔ معاملاتی و نه "
                   "جایگزین اطلاعیهٔ رسمی شرکت."),
    })


@router.get("/api/news/linked")
def api_news_linked(limit: int = 80, min_confidence: float = 0.4):
    """Headlines linked to a symbol but not necessarily extracted as events.

    The main news tab used to read only the `events` table, while symbol pages
    also show `news_symbols` and `news_impact` links. That made headlines
    visible on a symbol card yet absent from the global feed. Expose the linked
    set here; the UI deduplicates it against ordinary events.
    """
    cap = max(1, min(int(limit), 200))
    floor = max(0.0, min(float(min_confidence), 1.0))
    con = db.connect()
    try:
        NI.init(con)
        rows = con.execute(
            "WITH linked AS ("
            " SELECT ni.channel, ni.message_id, ni.symbol, 'impact' AS source,"
            " ni.confidence, ni.direction, ni.reason AS impact_reason,"
            " ni.analysis AS impact_analysis, n.posted_at, n.text"
            " FROM news_impact ni JOIN news_raw n"
            " ON n.channel=ni.channel AND n.message_id=ni.message_id"
            " UNION ALL"
            " SELECT ns.channel, ns.message_id, ns.symbol, ns.source,"
            " ns.confidence, ns.impact AS direction, NULL AS impact_reason,"
            " NULL AS impact_analysis, n.posted_at, n.text"
            " FROM news_symbols ns JOIN news_raw n"
            " ON n.channel=ns.channel AND n.message_id=ns.message_id"
            " WHERE ns.source IN ('model','impact') AND ns.confidence >= ?"
            "), picked AS ("
            " SELECT *, ROW_NUMBER() OVER (PARTITION BY channel, message_id"
            " ORDER BY CASE WHEN source='impact' THEN 0 ELSE 1 END,"
            " confidence DESC) AS rn FROM linked"
            ") SELECT channel, message_id, symbol, source, confidence, direction,"
            " impact_reason, impact_analysis, posted_at, text FROM picked"
            " WHERE rn=1 AND confidence >= ?"
            " ORDER BY posted_at DESC LIMIT ?",
            (floor, floor, cap)).fetchall()
    finally:
        con.close()
    items = []
    for r in rows:
        d = dict(r)
        d["event_type"] = "news"
        d["linked"] = True
        d["text"] = (d.get("text") or "")[:500]
        display_text.clean_fields(d, "text", "impact_reason", "impact_analysis")
        items.append(d)
    return JSONResponse({"ok": True, "items": items})


@router.get("/api/news/impact-status")
def api_news_impact_status():
    from live import events as E
    out = NI.status()
    out["keepalive"] = bool(E._keepalive_thread and E._keepalive_thread.is_alive())
    out["llm_available"] = E.ollama_cached()
    return JSONResponse(out)


@router.get("/api/news/impact-auto")
def api_news_impact_auto_status():
    return JSONResponse(AUTO.status())


@router.post("/api/news/impact-auto", dependencies=[Depends(auth.require_admin)])
def api_news_impact_auto_set(payload: dict):
    value = (payload or {}).get("enabled")
    if not isinstance(value, bool):
        return JSONResponse({"ok": False, "error": "enabled must be a boolean"},
                            status_code=422)
    return JSONResponse(AUTO.set_enabled(value))


@router.post("/api/news/impact-analyze")
def api_news_impact_analyze(request: Request, payload: dict):
    """Analyse one headline. The stored result is shared by every user, so only
    the admin may replace one that exists; others get the stored result."""
    data = payload or {}
    channel, message_id = data.get("channel"), data.get("message_id")
    if not isinstance(channel, str) or not isinstance(message_id, str) \
            or not channel or not message_id:
        return JSONResponse({"ok": False,
                             "error": "channel and message_id are required"},
                            status_code=422)
    return JSONResponse(NI.analyze_one(channel=channel,
                                       message_id=message_id,
                                       force=bool(data.get("force", True))
                                       and auth.is_admin(request)))


@router.post("/api/news/impacts/feedback")
def api_news_impact_feedback(request: Request, payload: dict):
    """Record the caller's verdict ("درست"/"نادرست") on one stored impact.

    Per-user quality signal for the news-impact layer; it never enters the
    trading engine and never alters the stored analysis.
    """
    data = payload or {}
    channel = data.get("channel")
    message_id = data.get("message_id")
    symbol = data.get("symbol")
    verdict = data.get("verdict")
    if not all(isinstance(v, str) and v for v in (channel, message_id, symbol)):
        return JSONResponse(
            {"ok": False, "error": "channel, message_id and symbol are required"},
            status_code=422)
    if verdict not in NI.FEEDBACK_VERDICTS:
        return JSONResponse(
            {"ok": False, "error": "verdict must be 'correct' or 'wrong'"},
            status_code=422)
    uid = auth.current_user(request)["user_id"]
    try:
        with db.session() as con:
            NI.init(con)
            out = NI.record_feedback(
                con, channel=channel, message_id=message_id, symbol=symbol,
                verdict=verdict, user_id=uid, note=str(data.get("note") or ""))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    return JSONResponse(out)
