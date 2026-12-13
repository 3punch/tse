"""Read-only HTTP view of per-headline symbol impact reasoning."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from live import db, display_text, news_impact as NI, news_impact_auto as AUTO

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


@router.get("/api/news/impact-status")
def api_news_impact_status():
    return JSONResponse(NI.status())


@router.get("/api/news/impact-auto")
def api_news_impact_auto_status():
    return JSONResponse(AUTO.status())


@router.post("/api/news/impact-auto")
async def api_news_impact_auto_set(payload: dict):
    value = (payload or {}).get("enabled")
    if not isinstance(value, bool):
        return JSONResponse({"ok": False, "error": "enabled must be a boolean"},
                            status_code=422)
    return JSONResponse(AUTO.set_enabled(value))


@router.post("/api/news/impact-analyze")
async def api_news_impact_analyze(payload: dict):
    data = payload or {}
    channel, message_id = data.get("channel"), data.get("message_id")
    if not isinstance(channel, str) or not isinstance(message_id, str) \
            or not channel or not message_id:
        return JSONResponse({"ok": False,
                             "error": "channel and message_id are required"},
                            status_code=422)
    return JSONResponse(NI.analyze_one(channel=channel,
                                       message_id=message_id,
                                       force=bool(data.get("force", True))))
