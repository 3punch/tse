"""Read-only arbitrage screening endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from live import arbitrage, arbitrage_log

router = APIRouter()


@router.get("/api/arbitrage/scan")
def api_arbitrage_scan():
    """Scan the latest snapshot; no order path exists behind this route."""
    return JSONResponse(arbitrage.scan())


@router.get("/api/arbitrage/signals")
def api_arbitrage_signals(limit: int = 50):
    """Recent logged scans, newest first. Read-only."""
    return JSONResponse({
        "ok": True,
        "items": arbitrage_log.recent(limit=limit),
        "notice": "تاریخچهٔ تشخیص است؛ هیچ سفارشی در آن ثبت نشده است.",
    })
