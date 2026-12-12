"""Read-only arbitrage screening endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from live import arbitrage

router = APIRouter()


@router.get("/api/arbitrage/scan")
def api_arbitrage_scan():
    """Scan the latest snapshot; no order path exists behind this route."""
    return JSONResponse(arbitrage.scan())
