"""Bourse/market-data, forward-study, profile and export routes.

Extracted from live/api.py (2026-12-26 cleanup). These handlers are thin
wrappers over live.bourse / live.forward / live.export / live.codal; moving
them unchanged keeps live/api.py focused on auth, the overview snapshot and
symbol detail. Research gating is path-based in live/api.py and applies to
these routes exactly as before (e.g. /api/forward/*, /api/corporate/sync).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from live import (auth, benchmark_view, bourse, codal, corporate, db,
                  display_text, export, forward, history, orderbook_recorder,
                  portfolio, profile)
from live.config import UNIVERSE

router = APIRouter()
ADMIN_ONLY = [Depends(auth.require_admin)]


def _bourse_symbol(symbol: str) -> str:
    if symbol not in UNIVERSE:
        raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return symbol


@router.get("/api/bourse/flow")
def api_bourse_flow(symbol: str, days: int = 5):
    """Display-only real vs legal money flow for one symbol."""
    return JSONResponse(bourse.flow(_bourse_symbol(symbol), days=days))


@router.get("/api/bourse/book")
def api_bourse_book(symbol: str):
    """Display-only current order book and queue state."""
    sym = _bourse_symbol(symbol)
    book = bourse.order_book(sym)
    if isinstance(book, dict) and book.get("available"):
        try:
            with db.connect() as con:
                orderbook_recorder.record_snapshot(con, sym, book)
        except Exception:                                          # noqa: BLE001
            pass
    return JSONResponse(book)


@router.get("/api/bourse/shareholders")
def api_bourse_shareholders(symbol: str, limit: int = 5):
    return JSONResponse(bourse.shareholders(_bourse_symbol(symbol), limit=limit))


@router.get("/api/bourse/indicators")
def api_bourse_indicators(symbol: str, days: int = 90):
    """Locally computed technical indicators; display-only, never a signal."""
    if symbol in benchmark_view.BENCHMARKS:
        return JSONResponse(benchmark_view.indicators(symbol, days=days))
    return JSONResponse(bourse.indicators(_bourse_symbol(symbol), days=days))


@router.get("/api/bourse/index")
def api_bourse_index(days: int = 120):
    return JSONResponse(bourse.index_history(days=days))


@router.get("/api/bourse/supervisor")
def api_bourse_supervisor(symbol: str, limit: int = 5):
    return JSONResponse(bourse.supervisor(_bourse_symbol(symbol), limit=limit))


@router.get("/api/bourse/corporate-actions")
def api_bourse_corporate(symbol: str | None = None, limit: int = 500):
    if symbol is not None:
        _bourse_symbol(symbol)
    return JSONResponse(corporate.load(symbol=symbol, limit=limit))


@router.post("/api/corporate/sync", dependencies=ADMIN_ONLY)
def api_corporate_sync(payload: dict | None = None):
    wanted = None
    if payload and payload.get("symbols"):
        wanted = [s.strip() for s in payload["symbols"].replace("،", ",").split(",") if s.strip()]
        bad = [s for s in wanted if s not in UNIVERSE]
        if bad:
            raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return JSONResponse(corporate.sync(wanted))


@router.get("/api/forward/status")
def api_forward_status(limit: int = 200):
    with db.connect() as con:
        return JSONResponse(forward.status(con, limit=limit))


@router.get("/api/forward/journal")
def api_forward_journal():
    with db.connect() as con:
        return JSONResponse(forward.status(con)["items"])


@router.get("/api/forward/report")
def api_forward_report():
    with db.connect() as con:
        text = forward.report_markdown(con)
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@router.post("/api/forward/tick", dependencies=ADMIN_ONLY)
def api_forward_tick():
    with db.connect() as con:
        return JSONResponse(forward.tick(con))


@router.get("/api/data-refresh/status")
def api_data_refresh_status():
    """Health of the continuous TGJU / daily-bar / 5-minute-bar refresh."""
    from live import data_refresh
    return JSONResponse(data_refresh.status())


@router.post("/api/history/refresh", dependencies=ADMIN_ONLY)
def api_history_refresh(days: int = 60):
    """Top up symbol chart history from the live exchange feed."""
    return JSONResponse(history.refresh_recent(days=days, verbose=False))


@router.get("/api/bourse/status")
def api_bourse_status():
    return JSONResponse(bourse.market_status())


@router.get("/api/bourse/screener")
def api_bourse_screener(preset: str = "gainers", limit: int = 10):
    if preset not in bourse.PRESETS:
        raise HTTPException(status_code=422, detail="preset: invalid")
    try:
        return JSONResponse(bourse.screener(preset=preset, limit=limit))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/bourse/heatmap")
def api_bourse_heatmap():
    return JSONResponse(bourse.heatmap())


@router.get("/api/bourse/watch-flow")
def api_bourse_watch_flow(symbols: str | None = None):
    wanted = [s.strip() for s in (symbols or "").replace("،", ",").split(",") if s.strip()]
    bad = [s for s in wanted if s not in UNIVERSE]
    if bad:
        raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return JSONResponse(bourse.watchlist_flow(wanted or None))


def _profile_of(request: Request) -> dict:
    """The signed-in user's own profile: watchlist, controls, holdings, alerts."""
    uid = auth.current_user(request)["user_id"]
    if uid == "local":
        return profile.load_profile()
    from live import user_store
    return {**profile._default(),
            **user_store.load_blob(uid, "profile", profile._default())}


@router.get("/api/portfolio")
def api_portfolio(request: Request):
    return JSONResponse(portfolio.evaluate(_profile_of(request)))


@router.get("/api/alerts/check")
def api_alerts_check(request: Request):
    return JSONResponse(portfolio.check_alerts(_profile_of(request)))


@router.get("/api/profile")
def api_profile_get(request: Request):
    return JSONResponse({"ok": True, **_profile_of(request)})


@router.put("/api/profile")
def api_profile_put(request: Request, payload: dict):
    uid = auth.current_user(request)["user_id"]
    if uid == "local":
        saved, errors = profile.save_profile(payload or {})
    else:
        from live import user_store
        data = payload or {}

        def change(cur: dict):
            new, bad = profile.merge(cur, data)
            return (None if bad else new), (new, bad)

        _, (saved, errors) = user_store.update_blob(
            uid, "profile", profile._default(), change)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    return JSONResponse({"ok": True, **saved})


def _csv_response(text: str, filename: str) -> Response:
    return Response(
        content=text, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "no-store"})


@router.get("/api/export/filter.csv")
def api_export_filter(
    sector: str | None = None,
    window: str | None = None,
    direction: str | None = None,
    growth_pct: float | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    watchlist: str | None = None,
    exclude_halted: bool = False,
    sort: str | None = None,
    descending: bool = True,
):
    from live import stock_filter as SF

    try:
        controls = SF.parse_controls(
            sector=sector, window=window, direction=direction,
            growth_pct=growth_pct, price_min=price_min, price_max=price_max,
            watchlist=watchlist, exclude_halted=exclude_halted,
            sort=sort, descending=descending)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    candidates, _ = SF.current_candidates()
    result = SF.apply_filters(candidates, controls)
    return _csv_response(export.filter_csv(result), "filter.csv")


@router.get("/api/export/codal.csv")
def api_export_codal(symbols: str | None = None, days: int = 7):
    if not 1 <= days <= 30:
        raise HTTPException(status_code=422, detail="days: must be 1..30")
    dto = codal.fetch_news(symbols=symbols, days=days)
    return _csv_response(export.codal_csv(dto), "codal.csv")


@router.get("/api/export/corporate_actions.csv")
def api_export_corporate_actions(symbol: str | None = None):
    if symbol is not None:
        _bourse_symbol(symbol)
    return _csv_response(export.corporate_csv(corporate.load(symbol=symbol)["items"]),
                         "corporate_actions.csv")


@router.get("/api/export/watchlist.csv")
def api_export_watchlist(request: Request):
    return _csv_response(export.watchlist_csv(_profile_of(request)["watchlist"]),
                         "watchlist.csv")


@router.get("/api/codal/letter")
def api_codal_letter(url: str):
    try:
        return JSONResponse(codal.letter_detail(url))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/codal/news")
def api_codal_news(symbols: str | None = None, days: int = 7):
    """Display-only disclosures; upstream failures degrade, never raise 500."""
    if not 1 <= days <= 30:
        raise HTTPException(status_code=422, detail="days: must be 1..30")
    try:
        result = codal.fetch_news(symbols=symbols, days=days)
        for item in result.get("items") or []:
            display_text.clean_fields(item, "title", "company_name")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JSONResponse(result)
