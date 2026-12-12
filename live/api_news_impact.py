"""Read-only HTTP view of per-headline symbol impact reasoning."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from live import db, news_impact as NI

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
