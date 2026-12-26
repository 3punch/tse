"""Local web app: paper-trading *research workbench*.

    python -m live.api            # then open http://127.0.0.1:8000

Two interfaces, kept deliberately separate:

    /api/state      legacy full snapshot (kept for compatibility)
    /api/overview   light summary for the shell, polled every few seconds
    /api/symbols    one row per name, with its live score
    /api/symbols/{s}  everything about one name: candles, news, exchange
                       notices, decisions, score arithmetic
    /api/benchmark   fixed-window strategy league, measured in gold units
    /api/sensitivity what happens to the league when ONE knob is moved
    /api/explain     plain-language glossary + per-parameter explanations
    /api/advisor     evidence-based plain-language answer for a beginner

The old dashboard sent ~100 KB of JSON every 5 seconds regardless of what the
user was looking at. Here the shell asks for a small overview and the symbol tab
asks only for the selected name. Nothing is hardcoded in the HTML; every number
comes from SQLite, the strategy registry, or the research reports.

Trading stays paper-only. There is no broker-credential path anywhere in here.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from live import (
    advisor,
    auth,
    analysis,
    audit,
    bale,
    benchmark,
    orderbook_recorder,
    telegram,
    benchmark_view,
    bourse,
    broker,
    corporate,
    codal,
    db,
    engine,
    events,
    explain,
    export,
    forward,
    history,
    llm_agent,
    news_impact_auto,
    product,
    portfolio,
    profile,
    profiles,
    runtime,
    scorer,
    strategies,
    symbols,
)
from live.config import (BARS_DIR, HORIZON, NEW_SYMBOLS, POLL_SECONDS,
                         RESEARCH_UNIVERSE, UNIVERSE, product_universe)

STATIC = Path(__file__).parent / "static"

# A2: the read-only audit view exposes only configuration-related A0 events.
CONFIG_AUDIT_TYPES = frozenset({
    "config.updated", "config.rejected", "config.legacy_ignored",
    "config.legacy_rejected", "config.settings_invalid", "config.write_failed",
})
AUDIT_VIEW_FIELDS = (
    "schema_version", "event_id", "timestamp_utc", "event_type", "actor",
    "source", "endpoint", "action", "target", "result", "reason", "severity",
    "previous_value", "new_value", "seq", "request_id",
)
AUDIT_DEFAULT_LIMIT = 50
AUDIT_MAX_LIMIT = 200
AUDIT_MAX_OFFSET = 10_000

_stop = threading.Event()
_worker: threading.Thread | None = None
# Startup health is surfaced in /api/overview. A backfill failure used to be
# swallowed here because backfill() returns {"ok": False} instead of raising.
_startup: dict = {}


def _warmup_scores() -> None:
    """Import the scoring stack before the first user request.

    CatBoost's first import can take over a minute on a cold container. Doing
    it in a daemon thread keeps the first dashboard paint from looking frozen.
    """
    try:
        with db.connect() as con:
            scorer.score(con, prefer=runtime.resolve()["scorer"])
    except Exception as e:                                        # noqa: BLE001
        print(f"[warmup] scoring unavailable: {type(e).__name__}: {e}", flush=True)


def _forward_loop(stop: threading.Event, seconds: int = 21600) -> None:
    """Forward-test cycle. Cadence and the decision window live in forward.py."""
    while not stop.is_set():
        try:
            with db.connect() as con:
                forward.tick(con)
        except Exception as e:                                    # noqa: BLE001
            print(f"[forward] cycle failed: {type(e).__name__}: {e}", flush=True)
        for _ in range(seconds):
            if stop.is_set():
                break
            time.sleep(1)



# Scores involve loading a CatBoost model and rebuilding 22 features. Cache
# them briefly so opening 20 symbol tabs does not retrain anything 20 times.
_SCORE_TTL = 60.0
_score_lock = threading.Lock()
_score_cache: dict = {"ts": 0.0, "df": None, "name": None, "threshold": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker
    auth.validate_runtime_config()
    db.init()
    _startup.clear()
    # Backfill on startup so a fresh checkout still gets full charts. Both
    # helpers report failure by return value, so check `ok` explicitly.
    try:
        res = history.backfill(verbose=False)
        _startup["backfill"] = res
        if not res.get("ok"):
            print(f"[startup] BACKFILL FAILED: {res.get('error')} "
                  f"missing={res.get('missing')} remaining={res.get('missing_after')}",
                  flush=True)
    except Exception as e:                                        # noqa: BLE001
        _startup["backfill"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        print(f"[startup] BACKFILL ERROR: {type(e).__name__}: {e}", flush=True)
    try:
        _startup["watch_backfill"] = history.backfill_watch(verbose=False)
    except Exception as e:                                        # noqa: BLE001
        _startup["watch_backfill"] = {"ok": False,
                                      "error": f"{type(e).__name__}: {e}"}
    try:
        with db.connect() as con:
            n = con.execute("SELECT COUNT(*) FROM news_symbols").fetchone()[0]
        if n == 0:
            r = symbols.rebuild(verbose=False)
            _startup["news_symbols"] = {"ok": True, **r}
        else:
            _startup["news_symbols"] = {"ok": True, "links": n, "skipped": True}
    except Exception as e:                                        # noqa: BLE001
        _startup["news_symbols"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        print(f"[startup] SYMBOL LINK ERROR: {type(e).__name__}: {e}", flush=True)
    _worker = threading.Thread(target=engine.loop, args=(_stop,), daemon=True)
    _worker.start()
    _forward_worker = threading.Thread(target=_forward_loop, args=(_stop,), daemon=True)
    _forward_worker.start()
    threading.Thread(target=_warmup_scores, daemon=True).start()
    events.start_keepalive(_stop)
    from live import data_refresh
    data_refresh.start(_stop)
    news_impact_auto.start(_stop)
    bale.start(_stop)
    telegram.start(_stop)
    yield
    _stop.set()


app = FastAPI(title="همراه سرمایه — ابزار رصد بورس", lifespan=lifespan)

# Timeframe/feature, screener, watchlist and alert routes live in their own
# module: they read the local parquet bar store rather than SQLite, and folding
# them in here would push the largest file in the project past 2,000 lines.
from live import display_text                                      # noqa: E402
from live.api_features import router as features_router          # noqa: E402
from live.api_arbitrage import router as arbitrage_router        # noqa: E402
from live.api_bale import router as bale_router                  # noqa: E402
from live.api_telegram import router as telegram_router          # noqa: E402
from live.api_news_impact import router as news_impact_router    # noqa: E402
from live.api_labs import router as labs_router                  # noqa: E402
from live.api_tts import router as tts_router                    # noqa: E402

app.include_router(features_router)
app.include_router(arbitrage_router)
app.include_router(bale_router)
app.include_router(telegram_router)
app.include_router(news_impact_router)
app.include_router(labs_router)
app.include_router(tts_router)


# Settings and jobs that every user shares. Anything that writes one user's own
# data must go through that user's id instead; `tests/test_shared_routes.py`
# fails when a new write route is in neither group.
ADMIN_ONLY = [Depends(auth.require_admin)]

RESEARCH_PREFIXES = (
    "/api/benchmark", "/api/sensitivity", "/api/strategies",
    "/api/forward", "/api/trials", "/api/advisor/core",
    "/api/config/preview", "/api/config/trading", "/api/corporate/sync",
    "/api/export/corporate_actions.csv",
)
RESEARCH_ENABLED = os.environ.get("TSE_ENABLE_RESEARCH", "1") == "1"


def _research_path(path: str) -> bool:
    return any(path.startswith(p) for p in RESEARCH_PREFIXES)


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "media-src 'self' blob:; "
        "font-src 'self' data:; "
        "connect-src 'self'; "
        "worker-src 'self'; "
        "frame-ancestors 'self'; "
        "base-uri 'self'; "
        "form-action 'self'"
    ),
}


def _apply_security_headers(response):
    for k, v in _SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    if not RESEARCH_ENABLED and request.url.path.startswith("/api/"):
        if _research_path(request.url.path):
            return _apply_security_headers(
                JSONResponse({"ok": False, "error": "این قابلیت در نسخهٔ ابزار فعال نیست"},
                             status_code=404)
            )
    if not auth.ENABLED or auth.public_path(request.url.path):
        return _apply_security_headers(await call_next(request))
    if auth.valid_token(request.cookies.get(auth.COOKIE)):
        return _apply_security_headers(await call_next(request))
    if request.url.path.startswith("/api/"):
        return _apply_security_headers(
            JSONResponse({"ok": False, "error": "ورود لازم است"}, status_code=401)
        )
    return _apply_security_headers(RedirectResponse("/login", status_code=303))


@app.get("/login")
def login_page():
    return FileResponse(STATIC / "login.html",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/auth/status")
def auth_status(request: Request):
    u = auth.current_user(request)
    return JSONResponse({
        "ok": True,
        "enabled": auth.ENABLED,
        "multi_user": auth.MULTI_USER,
        "allow_register": auth.ALLOW_REGISTER,
        "username": u["username"] if auth.ENABLED else None,
        "user_id": u["user_id"],
        "authenticated": u["authenticated"],
        "is_admin": auth.is_admin(request),
    })


@app.post("/api/auth/login")
def auth_login(request: Request, payload: dict):
    uname = str((payload or {}).get("username") or "").strip().lower()
    ip = auth.client_ip(request)
    ip_key = ip
    acct_key = f"{ip}:{uname}"
    if auth.is_rate_limited("login_ip", ip_key, limit=25, window_s=300.0) or (
        uname and auth.is_rate_limited("login_acct", acct_key, limit=10, window_s=300.0)
    ):
        return JSONResponse(
            {"ok": False, "error": "تعداد تلاش های ناموفق زیاد است؛ چند دقیقه بعد دوباره امتحان کنید"},
            status_code=429,
        )
    user = auth.authenticate_login((payload or {}).get("username"),
                                   (payload or {}).get("password"))
    if user is None:
        auth.record_rate_event("login_ip", ip_key, window_s=300.0)
        if uname:
            auth.record_rate_event("login_acct", acct_key, window_s=300.0)
        return JSONResponse({"ok": False, "error": "نام کاربری یا رمز عبور نادرست است"},
                            status_code=401)
    auth.clear_rate_limit("login_ip", ip_key)
    if uname:
        auth.clear_rate_limit("login_acct", acct_key)
    response = JSONResponse({"ok": True, "username": user["username"], "user_id": user["id"]})
    response.set_cookie(
        auth.COOKIE,
        auth.make_token(
            user_id=user["id"],
            username=user["username"],
            session_version=user.get("session_version"),
        ),
        max_age=auth.TTL_S,
        httponly=True,
        secure=auth.cookie_secure(request),
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/auth/register")
def auth_register(request: Request, payload: dict):
    if not auth.ALLOW_REGISTER:
        return JSONResponse({"ok": False, "error": "ثبت نام عمومی در این سرور غیرفعال است"},
                            status_code=403)
    ip = auth.client_ip(request)
    if auth.is_rate_limited("register_ip", ip, limit=10, window_s=300.0):
        return JSONResponse(
            {"ok": False, "error": "تعداد درخواست های ثبت نام زیاد است؛ چند دقیقه بعد دوباره امتحان کنید"},
            status_code=429,
        )
    from live import user_store
    try:
        user = user_store.create_user(
            str((payload or {}).get("username") or ""),
            str((payload or {}).get("password") or ""),
        )
    except user_store.UserError as exc:
        auth.record_rate_event("register_ip", ip, window_s=300.0)
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    auth.record_rate_event("register_ip", ip, window_s=300.0)
    response = JSONResponse({"ok": True, "username": user["username"], "user_id": user["id"]})
    response.set_cookie(
        auth.COOKIE,
        auth.make_token(user_id=user["id"], username=user["username"], session_version=1),
        max_age=auth.TTL_S,
        httponly=True,
        secure=auth.cookie_secure(request),
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.revoke_token(request.cookies.get(auth.COOKIE))
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@app.post("/api/auth/password")
def auth_change_password(request: Request, payload: dict):
    u = auth.current_user(request)
    uid = u.get("user_id")
    if not u.get("authenticated") or not uid or uid == "local":
        return JSONResponse(
            {"ok": False, "error": "تغییر رمز برای کاربر ثبت شده در حالت چندکاربره فعال است"},
            status_code=400,
        )
    from live import user_store
    old_pw = str((payload or {}).get("current_password") or "")
    new_pw = str((payload or {}).get("new_password") or "")
    verified = user_store.authenticate(str(u.get("username") or ""), old_pw)
    if verified is None or verified["id"] != uid:
        return JSONResponse({"ok": False, "error": "رمز عبور فعلی نادرست است"}, status_code=401)
    try:
        sv = user_store.change_password(uid, new_pw)
    except user_store.UserError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    response = JSONResponse({"ok": True})
    response.set_cookie(
        auth.COOKIE,
        auth.make_token(user_id=uid, username=u.get("username"), session_version=sv),
        max_age=auth.TTL_S,
        httponly=True,
        secure=auth.cookie_secure(request),
        samesite="lax",
        path="/",
    )
    return response
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/api/health")
def api_health():
    """Process health only: no DB, scorer, model or network call.

    /api/overview loads the h3 scorer and can take ~10 s on a cold start,
    which made Docker mark a healthy process as unhealthy. Use this for probes.
    """
    try:
        trading = strategies.trading_enabled()
    except Exception as exc:                                       # noqa: BLE001
        # Fail closed on a settings-read error; keep the health contract.
        print(f"[health] trading state unavailable: {type(exc).__name__}",
              flush=True)
        trading = False
    return {"ok": True, "service": "web", "trading_enabled": trading}


TEHRAN_TZ = ZoneInfo("Asia/Tehran")


def _market_status(at: datetime | None = None) -> str:
    """Tehran market state: open / pre_open / closed.

    Never use the host clock directly: inside Docker it is usually UTC, which
    made the UI report the wrong market state for several hours every day.

    Delegates to `live.calendar_ir`, which knows the holidays. Before that this
    function tested `weekday() in (3, 4)` and nothing else, so on 22 Bahman or
    during Nowruz the UI claimed the market was open. It also returned only
    open/closed; `pre_open` distinguishes "before the bell" from "shut".
    """
    from live import calendar_ir as cal

    state = cal.get_calendar().today(at).get("state", "closed")
    # This function has always answered open/closed and callers branch on those
    # two strings, so the richer `pre_open` is folded back into `closed` here.
    # The full state is served by `/api/calendar/today`.
    return "open" if state == "open" else "closed"


def _counts(con) -> dict:
    return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("quotes", "bars_daily", "news_raw", "events",
                      "symbol_events", "decisions", "orders", "news_symbols")}


def _meta(con) -> dict:
    st = engine.state()
    cfg = runtime.resolve()
    settings = cfg["settings"]
    try:
        _, actual, _ = _scores()
    except Exception:                                             # noqa: BLE001
        actual = "unavailable"
    return {
        "decision_mode": cfg["decision_mode"],
        "llm_model": cfg["llm_model"],
        "llm_prompt_version": cfg["llm_prompt_version"],
        "llm_rule_hash": "llm-agent-v1",
        "llm_available": events.ollama_cached(),
        "scorer_declared": scorer.available(),
        "scorer_actual": actual,
        "scorer_requested": settings["scorer"],
        "rule_hash": scorer.live_rule_hash(actual),
        "active_strategy": settings["scorer"],
        "sleeve": cfg["sleeve"],
        "horizon": HORIZON,
        "quantile": cfg["quantile"],
        "cost_scenario": cfg["cost_scenario"],
        "rebalance_sessions": cfg["rebalance_sessions"],
        "news_backend": cfg["news_backend"],
        "news": {
            # Configured preference vs what actually ran. The pipeline used to
            # report only the former, which hid a lexicon-only fallback.
            "backend_configured": cfg["news_backend"],
            "backend_actual": st.get("news_backend_actual"),
            "backend_counts": st.get("news_backend_counts") or {},
            "backend_reason": st.get("news_backend_reason"),
            "backend_degraded": bool(st.get("news_backend_degraded")),
            "sources_ok": st.get("news_sources_ok", 0),
            "sources_failed": st.get("news_sources_failed", 0),
            "sources": st.get("news_sources") or {},
            "last_tick": st.get("news_tick"),
        },
        "poll_seconds": POLL_SECONDS,
        "market": _market_status(),
        "data_freshness": scorer.price_freshness(con),
        "startup": dict(_startup),
        "trading_enabled": cfg["trading_enabled"],
        "engine": st,
        "server_time": datetime.now(TEHRAN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "counts": _counts(con),
        "universe_size": len(UNIVERSE),
        "context": strategies.RESEARCH_CONTEXT,
    }


def _scores():
    """Return (DataFrame, scorer_name, threshold), cached for _SCORE_TTL.

    The cache key includes the saved scorer/quantile, so changing a setting in
    the UI invalidates it immediately instead of showing stale scores for a
    minute.
    """
    cfg = runtime.resolve()
    key = (cfg["scorer"], cfg["quantile"])
    now = time.time()
    with _score_lock:
        if (now - _score_cache["ts"] < _SCORE_TTL
                and _score_cache["df"] is not None
                and _score_cache.get("key") == key):
            return (_score_cache["df"], _score_cache["name"],
                    _score_cache["threshold"])
    with db.connect() as con:
        df, name = scorer.score(con, prefer=cfg["scorer"])
    thr = scorer.threshold(df, cfg["quantile"])
    with _score_lock:
        _score_cache.update(ts=now, df=df, name=name, threshold=thr, key=key)
    return df, name, thr


def _cached_score_map() -> dict:
    """Decorative scores for read-only list/detail endpoints, never a refresh.

    A cold scorer can take ~30s (h3 warm-up). Making the default chart page
    wait for that just to decorate a dropdown was a real first-paint bug.
    Scores here are a cache snapshot; /api/analysis remains the fresh source.
    """
    with _score_lock:
        df = _score_cache.get("df")
        thr = _score_cache.get("threshold")
    if df is None or getattr(df, "empty", True):
        return {}
    return _score_map_from(df, thr)


def _score_map_from(df, thr) -> dict:
    out = {}
    safe_thr = float(thr) if thr is not None and math.isfinite(float(thr)) else 0.0
    for i, r in df.reset_index(drop=True).iterrows():
        score = float(r["score"])
        if not math.isfinite(score):
            continue
        out[str(r["symbol"])] = {
            "rank": int(i) + 1,
            "score": score,
            "detail": str(r.get("detail", "")),
            "threshold": safe_thr,
            "gate_passed": bool(score >= safe_thr),
            "scorer": str(_score_cache.get("name") or ""),
        }
    return out


def _score_map() -> dict:
    try:
        df, name, thr = _scores()
    except Exception:                                             # noqa: BLE001
        return {}
    if df is None or df.empty:
        return {}
    return _score_map_from(df, thr)


# ---------------------------------------------------------------------------
# Legacy snapshot — unchanged shape, kept so nothing external breaks
# ---------------------------------------------------------------------------
def _enrich_events(events: list[dict]) -> list[dict]:
    """Attach a structured adjustment ratio to capital-increase events."""
    cache: dict[str, float | None] = {}
    markers = ("افزایش سرمایه", "تجدید ارزیابی", "سرمایه اسمی", "سهام جایزه")
    for event in events:
        if event.get("event_type") == "capital_increase":
            text = str(event.get("text") or "")
            if not any(mark in text for mark in markers):
                event["event_type"] = "other"
                event["symbol"] = None
                event["confidence"] = 0.0
        if event.get("event_type") != "capital_increase" or not event.get("symbol"):
            continue
        symbol = event["symbol"]
        if symbol not in cache:
            try:
                day = int(str(event.get("posted_at") or "")[:10].replace("-", ""))
            except (TypeError, ValueError):
                cache[symbol] = None
            else:
                cache[symbol] = corporate.ratio_near(symbol, day)
        ratio = cache[symbol]
        if ratio is not None:
            event["action_ratio"] = ratio
            if event.get("magnitude") is None:
                event["magnitude"] = ratio
    return events


def snapshot() -> dict:
    with db.connect() as con:
        book = broker.equity(con)

        prices = []
        for r in con.execute(
                "SELECT i.symbol, i.ins_code, q.last, q.close, q.ref, q.volume,"
                " q.trade_count, q.d_even, q.h_even, q.state "
                "FROM instruments i LEFT JOIN quotes q ON q.ins_code = i.ins_code "
                "AND q.id = (SELECT id FROM quotes WHERE ins_code = i.ins_code "
                "            ORDER BY d_even DESC, h_even DESC LIMIT 1) "
                "ORDER BY i.symbol"):
            last, ref = r["last"], r["ref"]
            chg = (last / ref - 1) if last and ref else None
            tradability, why = broker.tradability(con, r["symbol"])
            prices.append({
                "symbol": r["symbol"], "last": last, "close": r["close"],
                "ref": ref, "change_pct": chg,
                "volume": r["volume"], "trades": r["trade_count"],
                "state": r["state"], "tradability": tradability,
                "halted": tradability != broker.TRADABILITY_ALLOWED,
                "halt_note": why,
                "trade_date": r["d_even"], "trade_time": r["h_even"],
            })

        decisions = [dict(r) for r in con.execute(
            "SELECT id, decided_at, symbol, score_raw, threshold, action, reason,"
            " gate_passed, sleeve, rule_hash, cost, llm_event, llm_veto FROM decisions "
            "WHERE action <> 'HOLD' ORDER BY id DESC LIMIT 40")]

        orders = [dict(r) for r in con.execute(
            "SELECT id, created_at, symbol, side, qty, ref_price, status, note "
            "FROM orders ORDER BY id DESC LIMIT 40")]

        events = [dict(r) for r in con.execute(
            "SELECT e.id AS id, e.extracted_at AS extracted_at, e.channel AS channel,"
            " e.message_id AS message_id, e.posted_at AS posted_at,"
            " e.event_type AS event_type, e.symbol AS symbol,"
            " e.direction AS direction, e.confidence AS confidence, e.model AS model,"
            " e.symbol_source AS symbol_source,"
            " CASE WHEN n.text IS NOT NULL AND length(n.text) > length(e.text)"
            " THEN n.text ELSE e.text END AS text"
            " FROM events e LEFT JOIN news_raw n"
            " ON n.message_id = e.message_id AND n.channel = e.channel"
            " ORDER BY e.id DESC LIMIT 60")]

        meta = _meta(con)

    events = _enrich_events(events)
    for event in events:
        display_text.clean_fields(event, "text")
    return {
        "meta": meta,
        "portfolio": book,
        "prices": prices,
        "decisions": decisions,
        "orders": orders,
        "events": events,
    }


# ---------------------------------------------------------------------------
# Light endpoints for the new shell
# ---------------------------------------------------------------------------
def overview() -> dict:
    with db.connect() as con:
        return {"meta": _meta(con), "portfolio": broker.equity(con)}


def symbol_list() -> list[dict]:
    scores = _cached_score_map()
    # Only the configured universe is listed. `instruments` also holds rows for
    # names that were retired from the watch list (وزمین), and showing them
    # advertised a symbol the engine no longer tracks.
    marks = ",".join("?" for _ in UNIVERSE)
    with db.connect() as con:
        rows = con.execute(
            "SELECT i.symbol, i.name, i.ins_code, q.last, q.ref, q.close,"
            " q.volume, q.d_even, q.h_even, q.state,"
            " (SELECT COUNT(*) FROM bars_daily b WHERE b.ins_code = i.ins_code) AS n_bars,"
            " (SELECT COUNT(*) FROM symbol_events e WHERE e.symbol = i.symbol) AS n_events,"
            " (SELECT COUNT(*) FROM news_symbols n WHERE n.symbol = i.symbol) AS n_news"
            " FROM instruments i"
            " LEFT JOIN quotes q ON q.ins_code = i.ins_code AND q.id ="
            "   (SELECT id FROM quotes WHERE ins_code = i.ins_code"
            "    ORDER BY d_even DESC, h_even DESC LIMIT 1)"
            f" WHERE i.symbol IN ({marks})"
            " ORDER BY i.symbol", tuple(UNIVERSE)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            last, ref = d["last"], d["ref"]
            d["change_pct"] = (last / ref - 1) if last and ref else None
            tradability, why = broker.tradability(con, d["symbol"])
            d["tradability"] = tradability
            d["halted"] = tradability != broker.TRADABILITY_ALLOWED
            d["halt_note"] = why
            d["score"] = scores.get(d["symbol"])
            prof = profiles.get(d["symbol"])
            d["sector"] = prof.get("sector")
            d["summary"] = prof.get("summary")
            out.append(d)
    for sym in benchmark_view.BENCHMARKS:
        prof = profiles.get(sym)
        q = benchmark_view.quote(sym)
        out.append({"symbol": sym, "name": prof.get("name", sym),
                    "ins_code": f"benchmark:{sym}", "last": q["last"],
                    "close": q["close"], "ref": q["ref"], "volume": 0,
                    "d_even": q["trade_date"], "h_even": None, "state": None,
                    "change_pct": q["change_pct"], "n_bars": len(benchmark_view._series(sym)),
                    "n_events": 0,
                    "n_news": con.execute(
                        "SELECT COUNT(*) FROM news_symbols WHERE symbol = ?",
                        (sym,)).fetchone()[0],
                    "tradability": "benchmark",
                    "halted": False, "halt_note": "",
                    "sector": prof.get("sector"), "summary": prof.get("summary"),
                    "is_benchmark": True})
    out.sort(key=lambda x: x["symbol"])
    return out


def symbol_detail(sym: str, candles: int = 400,
                  min_confidence: float | None = None) -> dict | None:
    if sym in benchmark_view.BENCHMARKS:
        return benchmark_view.detail(
            sym, candles_n=candles,
            min_confidence=(runtime.resolve()["news_min_confidence"]
                            if min_confidence is None else min_confidence))
    # None means "use the user's saved setting". An explicit query parameter
    # still overrides it, so tests and power users can ask for any threshold.
    if min_confidence is None:
        min_confidence = runtime.resolve()["news_min_confidence"]
    with db.connect() as con:
        inst = con.execute(
            "SELECT ins_code, symbol, name FROM instruments WHERE symbol = ?",
            (sym,)).fetchone()
        if inst is None:
            return None
        ins = inst["ins_code"]

        q = con.execute(
            "SELECT * FROM quotes WHERE ins_code = ?"
            " ORDER BY d_even DESC, h_even DESC LIMIT 1", (ins,)).fetchone()
        quote = dict(q) if q else None
        if quote and quote.get("last") and quote.get("ref"):
            quote["change_pct"] = quote["last"] / quote["ref"] - 1

        bars = [dict(r) for r in con.execute(
            "SELECT d_even, open, high, low, close, ref, volume, value,"
            " trade_count, last_price FROM bars_daily WHERE ins_code = ?"
            " ORDER BY d_even DESC LIMIT ?", (ins, candles))]
        bars.reverse()
        for b in bars:
            d = str(b["d_even"])
            b["date"] = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
            b["px"] = b["last_price"] if b["last_price"] is not None else b["close"]

        news = symbols.headlines_for(con, sym, limit=60,
                                     min_confidence=min_confidence)
        for item in news:
            display_text.clean_fields(item, "text", "phrase",
                                      "impact_reason", "impact_analysis")
        strict_news = sum(1 for n in news if (n["confidence"] or 0) >= 0.55)

        xchg = [dict(r) for r in con.execute(
            "SELECT event_type, gregorian, jalali, title, description,"
            " old_value, new_value FROM symbol_events WHERE symbol = ?"
            " ORDER BY gregorian DESC LIMIT 60", (sym,))]

        decisions = [dict(r) for r in con.execute(
            "SELECT decided_at, session_date, score_raw, score_cal, threshold,"
            " expected_excess, cost, gate_passed, action, reason, rule_hash,"
            " llm_event, llm_veto"
            " FROM decisions WHERE symbol = ? AND action <> 'HOLD' "
            "ORDER BY id DESC LIMIT 40", (sym,))]

        tradability, halt_note = broker.tradability(con, sym)
        halted = tradability != broker.TRADABILITY_ALLOWED
        n_bars = con.execute(
            "SELECT COUNT(*) FROM bars_daily WHERE ins_code = ?", (ins,)).fetchone()[0]

    return {
        "symbol": sym,
        "name": inst["name"],
        "profile": profiles.get(sym),
        "ins_code": ins,
        "quote": quote,
        "tradability": tradability,
        "halted": halted,
        "halt_note": halt_note,
        "candles": bars,
        "news": news,
        "news_strict": strict_news,
        "news_weak": len(news) - strict_news,
        "exchange_events": xchg,
        "decisions": decisions,
        "score": _cached_score_map().get(sym),
        "coverage": {
            "candles": n_bars,
            "news_headlines": len(news),
            "exchange_events": len(xchg),
            "decisions": len(decisions),
        },
        "attribution_note": (
            "پیوند خبر به نماد فقط برای نمایش است و وارد موتور معامله نمی شود. "
            "منبع و اطمینان هر پیوند در جدول اخبار مشخص شده است."),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def _dashboard_page():
    # The static dashboard is bind-mounted and changes without an image build;
    # force browsers/preview panels to revalidate instead of showing a stale UI.
    return FileResponse(STATIC / "index.html",
                        headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/")
def index():
    return _dashboard_page()


@app.get("/product")
def product_index():
    return _dashboard_page()


@app.get("/workbench")
def workbench_index():
    return _dashboard_page()


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest",
                        media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache",
                                 "Service-Worker-Allowed": "/"})


@app.get("/api/product")
def api_product_info(request: Request):
    info = product.product_info()
    uid = auth.current_user(request)["user_id"]
    if uid != "local":
        from live import user_store
        info["profile"], _ = product.merge_profile(
            user_store.load_blob(uid, "product_profile", {}), {})
    return JSONResponse(info)


@app.post("/api/product/profile")
def api_product_profile(request: Request, payload: dict):
    uid = auth.current_user(request)["user_id"]
    if uid == "local":
        prof, errors = product.save_profile(payload or {})
    else:
        from live import user_store

        def change(cur: dict):
            new, bad = product.merge_profile(cur, payload or {})
            return (None if bad else new), (new, bad)

        _, (prof, errors) = user_store.update_blob(uid, "product_profile", {}, change)
    if errors:
        return JSONResponse({"ok": False, "errors": errors,
                             "profile": prof}, status_code=422)
    return {"ok": True, "profile": prof}


@app.get("/api/product/brief")
def api_product_brief():
    try:
        cfg = runtime.resolve()
        with db.connect() as con:
            meta = {
                "market": _market_status(),
        "data_freshness": scorer.price_freshness(con),
                "decision_mode": cfg["decision_mode"],
                "cost_scenario": cfg["cost_scenario"],
                "counts": _counts(con),
                "engine": engine.state(),
            }
            syms = product.light_symbols(con)
            decisions = [dict(r) for r in con.execute(
                "SELECT action, reason, rule_hash, llm_veto "
                "FROM decisions ORDER BY id DESC LIMIT 40")]
        return JSONResponse(product.brief(meta, syms, decisions))
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@app.get("/api/state")
def api_state():
    return JSONResponse(snapshot())


@app.get("/api/overview")
def api_overview():
    return JSONResponse(overview())


@app.get("/api/strategies")
def api_strategies():
    c = strategies.catalogue()
    c["strategies"] = explain.enriched_strategies()
    return JSONResponse(c)


@app.get("/api/config")
def api_config_get():
    c = strategies.catalogue()
    return JSONResponse({
        "settings": c["settings"],
        # Paper-trading state is deliberately not a tunable: it is reported
        # separately so the UI can render a dedicated control and can show the
        # phrase it must ask the operator to type.
        "trading": {
            "enabled": c["settings"][strategies.TRADING_KEY],
            "confirmation_phrase": strategies.TRADING_CONFIRM_PHRASE,
        },
        "tunables": explain.enriched_tunables(),
        "goals": strategies.GOALS,
        "universes": {
            "research": RESEARCH_UNIVERSE,
            "new": NEW_SYMBOLS,
            "live": UNIVERSE,
            # What the product can actually show: UNIVERSE plus everything with
            # a store on disk. `live` stays the frozen list so the UI does not
            # silently change meaning as data grows.
            "stored": product_universe(),
        },
        "frozen": c["frozen"],
        "context": c["context"],
    })


@app.post("/api/config/preview")
async def api_config_preview(payload: dict):
    """Replay the historical league with an unsaved parameter patch."""
    patch = payload.get("patch") or {}
    errors = []
    for key, value in patch.items():
        ok, why = strategies.validate(key, value)
        if not ok:
            errors.append(f"{key}: {why}")
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    try:
        return JSONResponse(benchmark.preview_settings(
            patch, payload.get("window") or "all"))
    except ValueError as e:
        return JSONResponse({"ok": False, "errors": [str(e)]}, status_code=422)
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


def _safe_config_errors(errors: list[str]) -> str:
    """Only allowlisted field names survive; no client-supplied keys or values."""
    allowed = set(strategies.TUNABLES) | {strategies.TRADING_KEY}
    parts = []
    for err in errors[:3]:
        key, sep, why = err.partition(": ")
        parts.append(f"{key}: {why[:80]}" if sep and key in allowed
                     else "invalid field")
    return "; ".join(parts)[:300]


def _config_audit(event_type: str, *, result: str, request_id: str,
                  changed: dict | None = None, reason: str = "",
                  failure: str = "", severity: str = "info") -> bool:
    """Append one configuration audit event; never raise into the config path.

    Only allowlisted tunable names and their safe scalar values are recorded;
    no request payload, header or credential can reach the event.
    """
    metadata: dict = {}
    if failure:
        metadata["failure_category"] = failure
    event = {
        "event_type": event_type,
        "actor": audit.local_actor(),
        "source": "api",
        "endpoint": "PUT /api/config",
        "action": "save",
        "target": "user_settings",
        "result": result,
        "severity": severity,
        "metadata": metadata,
        "request_id": request_id,
    }
    if changed:
        keys = sorted(k for k in changed if k in strategies.TUNABLES)
        if keys:
            metadata["changed_keys"] = keys[:64]
            event["previous_value"] = {k: changed[k][0] for k in keys}
            event["new_value"] = {k: changed[k][1] for k in keys}
    if reason:
        event["reason"] = reason
    try:
        audit.append_event(event)
        return True
    except Exception as exc:                                       # noqa: BLE001
        print(f"[audit] {event_type} not recorded: {type(exc).__name__}", flush=True)
        return False


@app.put("/api/config", dependencies=ADMIN_ONLY)
async def api_config_put(payload: dict):
    """Save ordinary tunables. This route can never move paper-trading state.

    A2 records the *actual* persisted diff (computed under the settings lock),
    not the requested payload. A rejected request stays rejected even if the
    audit sink is broken; an audited success claim is only emitted when the
    audit append actually succeeded.
    """
    request_id = uuid.uuid4().hex[:12]
    patch = payload or {}
    try:
        with strategies._SETTINGS_LOCK:
            before = strategies.load_settings()
            settings, errors, ignored = strategies.apply_settings_patch(patch)
    except Exception as exc:                                       # noqa: BLE001
        _config_audit("config.write_failed", result="failed",
                      request_id=request_id, reason=f"{type(exc).__name__}",
                      failure="settings_persistence", severity="critical")
        return JSONResponse({
            "ok": False, "errors": ["configuration could not be persisted"],
            "request_id": request_id}, status_code=500)

    after = dict(settings)
    changed = {k: (before.get(k), after.get(k)) for k in after
               if k in strategies.TUNABLES and before.get(k) != after.get(k)}
    warning: str | None = None

    if errors:
        legacy = strategies.TRADING_KEY in patch and any(
            e.startswith(f"{strategies.TRADING_KEY}:") for e in errors)
        event_type = "config.legacy_rejected" if legacy else "config.rejected"
        reason = ("legacy trading field would change state" if legacy
                  else _safe_config_errors(errors))
        if not _config_audit(event_type, result="rejected", request_id=request_id,
                             reason=reason, failure="validation",
                             severity="warning"):
            warning = "rejection could not be audited"
        response = {"ok": False, "errors": errors, "settings": settings}
        if warning:
            response["audit_warning"] = warning
        return JSONResponse(response, status_code=422)

    if ignored and not _config_audit("config.legacy_ignored", result="ignored",
                                     request_id=request_id,
                                     reason="legacy field repeated stored value"):
        warning = "ignored field could not be audited"
    if changed and not _config_audit("config.updated", result="success",
                                     request_id=request_id, changed=changed):
        warning = "settings persisted but change could not be audited"

    # The league is cached on the resolved params; a settings change must
    # invalidate it or the UI would keep showing the old result.
    benchmark.invalidate()
    response = {"ok": True, "settings": settings, "ignored": ignored}
    if warning:
        response["audit_warning"] = warning
    return response


def _bounded_int(raw: str | None, default: int, minimum: int, maximum: int) -> int:
    """Strict integer parse with safe normalisation; never trusts client sizes."""
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _scrub_reason(value: object) -> str:
    text = str(value)[:300]
    text = re.sub(r"[A-Za-z]:[\\/][^\s,;]+", "<path>", text)
    text = re.sub(r"(?<![\w])/(?:Users|home|app|tmp)/[^\s,;]+", "<path>", text)
    text = re.sub(r"(?i)\b(password|token|secret|api[_-]?key)\b\s*[:=]?\s*\S+",
                  r"\1=<redacted>", text)
    text = re.sub(r"\b[A-Za-z0-9]{12,}\b", "<redacted>", text)
    return text


def _audit_event_view(record: dict) -> dict | None:
    """Project one schema-valid configuration event, or skip it entirely."""
    if (not isinstance(record, dict)
            or record.get("event_type") not in CONFIG_AUDIT_TYPES):
        return None
    try:
        audit._validate_record(record, chained=True)
    except audit.AuditError:
        return None
    view = {k: record[k] for k in AUDIT_VIEW_FIELDS if k in record}
    if "reason" in view:
        view["reason"] = _scrub_reason(view["reason"])
    return view


@app.get("/api/audit/config")
def api_audit_config(limit: str | None = None, offset: str | None = None):
    """Read-only, bounded view of configuration audit events.

    Pagination: ``limit`` defaults to 50 and is clamped to 1..200; ``offset``
    defaults to 0 and is clamped to 0..10000, which also bounds the internal
    pagination window. Malformed integers fall back
    to the defaults. Events are newest-first; the audit path always comes from
    the trusted A0 resolver, never from request parameters.
    """
    page_limit = _bounded_int(limit, AUDIT_DEFAULT_LIMIT, 1, AUDIT_MAX_LIMIT)
    page_offset = _bounded_int(offset, 0, 0, AUDIT_MAX_OFFSET)
    target = audit.audit_path()
    checked = audit.verify(target)                 # read-only, no repair
    integrity = {
        "valid": checked.valid,
        "record_count": checked.record_count,
        "last_seq": checked.last_seq,
        "errors": list(checked.errors),
        "partial_tail": checked.partial_tail,
    }
    if not integrity["valid"] or not target.exists():
        return {"ok": True, "events": [], "limit": page_limit,
                "offset": page_offset, "total": 0, "audit_integrity": integrity}

    window: deque = deque(maxlen=page_offset + page_limit)
    total = 0
    try:
        with open(target, "rb") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                view = _audit_event_view(record)
                if view is None:
                    continue
                total += 1
                window.append(view)
    except OSError:
        return JSONResponse({"ok": False, "error": "audit log unavailable"},
                            status_code=500)

    newest_first = list(reversed(window))
    return {"ok": True,
            "events": newest_first[page_offset:page_offset + page_limit],
            "limit": page_limit, "offset": page_offset, "total": total,
            "audit_integrity": integrity}


def _trading_audit(event_type: str, *, result: str, previous: bool, requested: bool,
                   new: bool | None = None, changed: bool = False, reason: str = "",
                   failure: str = "", severity: str = "info",
                   request_id: str = "") -> bool:
    """Append one trading audit event; never raise into the trading path.

    `result` distinguishes an attempt ("observed") from a terminal outcome.
    Confirmation text is never passed here, so it cannot reach the audit file.
    Returns False when the sink is unavailable; callers decide the policy.
    """
    metadata: dict = {"requested": requested, "changed": changed}
    if failure:
        metadata["failure_category"] = failure
    event = {
        "event_type": event_type,
        "actor": audit.local_actor(),
        "source": "api",
        "action": "enable" if requested else "disable",
        "target": strategies.TRADING_KEY,
        "result": result,
        "severity": severity,
        "previous_value": previous,
        "new_value": requested if new is None else new,
        "metadata": metadata,
        "request_id": request_id,
    }
    if reason:
        event["reason"] = reason
    try:
        audit.append_event(event)
        return True
    except Exception as exc:                                       # noqa: BLE001
        # Report only the exception type: messages can contain paths.
        print(f"[audit] {event_type} not recorded: {type(exc).__name__}", flush=True)
        return False


@app.put("/api/config/trading", dependencies=ADMIN_ONLY)
async def api_config_trading(payload: dict):
    """Change paper-trading state. The only route that may move this flag.

    Enabling requires the exact confirmation phrase; disabling never does, so
    the safe direction is always available. The phrase is an
    accidental-activation control, NOT authentication: GET /api/config returns
    it, so any local client can read and replay it. Real access control on this
    endpoint is a separate, unimplemented concern.

    A1 audit policy: enable is fail-closed (attempt event before the settings
    write, rollback if the terminal event cannot be recorded); disable is
    fail-open (persist first, warn if the audit event fails). Event types and
    `result` values are deliberately separate: "observed" is an attempt,
    "success"/"failed"/"ignored"/"rejected"/"fail_closed" are terminal.
    """
    request_id = uuid.uuid4().hex[:12]

    def emit(event_type: str, **fields) -> bool:
        return _trading_audit(event_type, request_id=request_id, **fields)

    if not isinstance(payload, dict):
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=False,
             reason="payload must be an object", failure="invalid_payload",
             severity="warning")
        return _invalid(["payload must be an object"])

    enabled = payload.get("enabled")
    ok, why = strategies.validate_trading(enabled)
    if not ok:
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=False,
             reason="enabled must be a JSON boolean", failure="invalid_payload",
             severity="warning")
        return _invalid([f"enabled: {why}"])

    if enabled and payload.get("confirm") != strategies.TRADING_CONFIRM_PHRASE:
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=True,
             reason="confirmation mismatch", failure="confirmation_mismatch",
             severity="warning")
        phrase = strategies.TRADING_CONFIRM_PHRASE
        return _invalid([f'confirm: type "{phrase}" to enable paper order booking'])

    # Keep the settings lock across the terminal audit event: the terminal
    # event and any rollback are then a compare-and-swap against other trading
    # requests. Lock order stays settings -> audit; A0 never takes this lock.
    warning: str | None = None
    with strategies._SETTINGS_LOCK:
        current = strategies.trading_enabled()
        if current == enabled:
            emit("trading.noop", result="ignored", previous=current,
                 requested=enabled, new=current, changed=False)
            return {"ok": True, "trading_enabled": current,
                    "previous": current, "changed": False}

        if enabled and not emit("trading.enabled", result="observed",
                                previous=current, requested=True, new=False,
                                reason="enable attempt"):
            return JSONResponse({
                "ok": False, "trading_enabled": False,
                "errors": ["enable blocked: audit precondition failed"],
                "request_id": request_id}, status_code=503)

        try:
            outcome = strategies.set_trading_enabled(enabled)
        except Exception as exc:                                   # noqa: BLE001
            emit("trading.enabled" if enabled else "trading.disabled",
                 result="failed", previous=current, requested=enabled,
                 new=current, reason=f"{type(exc).__name__}",
                 failure="settings_persistence", severity="critical")
            return JSONResponse({
                "ok": False, "trading_enabled": current,
                "errors": ["trading state could not be persisted"],
                "request_id": request_id}, status_code=500)

        event_type = "trading.enabled" if enabled else "trading.disabled"
        if not outcome["changed"]:
            emit("trading.noop", result="ignored", previous=outcome["previous"],
                 requested=enabled, new=outcome["current"], changed=False,
                 reason="state changed concurrently")
        elif not emit(event_type, result="success", previous=outcome["previous"],
                      requested=enabled, new=outcome["current"], changed=True,
                      severity="critical" if enabled else "warning"):
            if enabled:
                # Compare-and-swap rollback: only undo THIS request's write.
                observed = strategies.trading_enabled()
                still_enabled = observed is True
                if still_enabled:
                    strategies.set_trading_enabled(False)
                    final_state = False
                else:
                    final_state = observed
                emit("trading.rejected",
                     result="fail_closed" if still_enabled else "failed",
                     previous=outcome["previous"], requested=True,
                     new=final_state, failure="audit_terminal",
                     reason=("terminal audit event failed; rolled back"
                             if still_enabled else
                             "terminal audit event failed; state superseded"),
                     severity="critical")
                return JSONResponse({
                    "ok": False, "trading_enabled": final_state,
                    "errors": ["enable aborted: audit record could not be persisted"],
                    "request_id": request_id}, status_code=503)
            emit("audit.write_failed", result="failed", previous=True,
                 requested=False, new=False, failure="audit_append",
                 severity="critical")
            warning = "disable was persisted but its audit event failed"

    if outcome["changed"]:
        benchmark.invalidate()
    response = {"ok": True, "trading_enabled": outcome["current"],
                "previous": outcome["previous"], "changed": outcome["changed"]}
    if warning:
        response["audit_warning"] = warning
    return response


# ---------------------------------------------------------------------------
# Research league + beginner-facing explanation layer
# ---------------------------------------------------------------------------
@app.get("/api/benchmark")
def api_benchmark(window: str = "all", preset: str = "settings"):
    try:
        return JSONResponse(benchmark.run(window, preset))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@app.get("/api/sensitivity")
def api_sensitivity(param: str = "sleeve", window: str = "all",
                    preset: str = "settings"):
    try:
        return JSONResponse(benchmark.sensitivity(param, window, preset))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@app.get("/api/explain")
def api_explain():
    return JSONResponse(explain.catalogue())


@app.get("/api/advisor")
def api_advisor():
    return JSONResponse(explain.advisor())


# ---------------------------------------------------------------------------
# Deterministic Advisor Core — paper review only, separate from static advisor
# ---------------------------------------------------------------------------
def _advisor_shadow(context: dict) -> dict:
    """Optional Qwen shadow proposal. Never affects ranking."""
    try:
        result = llm_agent.propose(context)
        proposal = result.proposal or {}
        return {
            "status": result.audit.get("status", "unavailable"),
            "proposals": [{
                "symbol": proposal.get("symbol"),
                "action": proposal.get("action"),
                "reason": proposal.get("reason", ""),
            }],
        }
    except Exception as e:                                        # noqa: BLE001
        return {"status": "unavailable",
                "reason": f"{type(e).__name__}: {e}"}


def _advisor_params(payload: dict | None) -> tuple[dict, list[str]]:
    payload = payload or {}
    patch = payload.get("params") or {}
    for key in ("universe", "horizon", "max_candidates", "scorer",
                "cost_scenario", "min_score", "allow_halted",
                "exclude_stale", "risk_tolerance", "min_liquidity",
                "as_of", "weights"):
        if key in payload:
            patch[key] = payload[key]
    if "universe" in patch:
        patch["universe_mode"] = patch.pop("universe")
    if "horizon" in patch:
        patch["horizon_sessions"] = patch.pop("horizon")
    return advisor.validate_params(patch)


@app.get("/api/advisor/core")
def api_advisor_core(
    universe: str | None = None, horizon: int | None = None,
    scorer_name: str | None = None, max_candidates: int | None = None,
    as_of: str | None = None, shadow: bool = False,
    risk_tolerance: str | None = None, min_liquidity: float | None = None,
    allow_halted: bool | None = None, cost_scenario: str | None = None,
    min_score: float | None = None, exclude_stale: bool | None = None,
    weights: str | None = None,
):
    # The UI sends every control on this GET. Accept them all with real types
    # (FastAPI converts the query strings) so the displayed report matches the
    # settings the user actually chose; previously three controls were dropped.
    patch = {}
    if universe is not None:
        patch["universe_mode"] = universe
    if horizon is not None:
        patch["horizon_sessions"] = horizon
    if scorer_name is not None:
        patch["scorer"] = scorer_name
    if max_candidates is not None:
        patch["max_candidates"] = max_candidates
    if as_of is not None and as_of.strip():
        patch["as_of"] = as_of
    for key, value in (
        ("risk_tolerance", risk_tolerance),
        ("min_liquidity", min_liquidity),
        ("allow_halted", allow_halted),
        ("cost_scenario", cost_scenario),
        ("min_score", min_score),
        ("exclude_stale", exclude_stale),
    ):
        if value is not None:
            patch[key] = value
    if weights is not None:
        try:
            patch["weights"] = json.loads(weights)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422, detail="weights: must be a JSON object")
    params, errors = advisor.validate_params(patch)
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    with db.connect() as con:
        report = advisor.build_report(
            con, params, shadow_fn=_advisor_shadow if shadow else None)
    return JSONResponse(report)


@app.post("/api/advisor/core/preview")
async def api_advisor_core_preview(payload: dict):
    base_patch = payload.get("base") or {}
    patch = payload.get("patch") or {}
    base_params, b_errors = _advisor_params({"params": base_patch})
    new_params, n_errors = _advisor_params({"params": {**base_patch, **patch}})
    errors = b_errors + n_errors
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    with db.connect() as con:
        before = advisor.build_report(con, base_params)
        after = advisor.build_report(con, new_params)
    before_symbols = [c["symbol"] for c in before["candidates"]]
    after_symbols = [c["symbol"] for c in after["candidates"]]
    return JSONResponse({
        "ok": True,
        "same_ranking": before_symbols == after_symbols,
        "before": {
            "report_hash": before["report_hash"],
            "explanation_hash": before["explanation_hash"],
            "candidates": before_symbols,
            "scores": {c["symbol"]: c["primary_score"] for c in before["candidates"]},
        },
        "after": {
            "report_hash": after["report_hash"],
            "explanation_hash": after["explanation_hash"],
            "candidates": after_symbols,
            "scores": {c["symbol"]: c["primary_score"] for c in after["candidates"]},
        },
        "note": "Same data, only parameters changed. Not a profitability claim.",
    })


@app.post("/api/advisor/core/save", dependencies=ADMIN_ONLY)
async def api_advisor_core_save(payload: dict):
    params, errors = _advisor_params(payload)
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    with db.connect() as con:
        report = advisor.build_report(
            con, params, shadow_fn=_advisor_shadow if payload.get("shadow") else None)
        saved = advisor.save_report(con, report)
    return JSONResponse({"ok": True, **saved, "report": report})


@app.get("/api/advisor/core/reports/{report_hash}")
def api_advisor_core_report(report_hash: str):
    with db.connect() as con:
        report = advisor.load_report(con, report_hash)
    if report is None:
        raise HTTPException(status_code=404, detail="advisor report not found")
    return JSONResponse(report)


@app.get("/api/lab/visual")
def api_lab_visual(
    goal: str = "balanced", horizon: str | None = None,
    risk: str | None = None, score: str | None = None,
    complete: bool | None = None, show_halted: bool | None = None,
    limit: int | None = None, liquidity: str | None = None,
    min_liquidity: int | None = None, cost: str | None = None,
):
    """Read-only playground: explainable candidate facts, no score or rank."""
    try:
        with db.connect() as con:
            translated = analysis.translate(
                goal=goal, horizon=horizon, risk=risk, score=score,
                complete=complete, show_halted=show_halted, limit=limit,
                liquidity=liquidity, min_liquidity=min_liquidity, cost=cost)
            report = advisor.build_report(con, translated["params"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    items = []
    for c in report["candidates"]:
        reason, warnings = analysis.reason_for(c)
        items.append({
            "symbol": c["symbol"],
            "reason": reason,
            "warnings": warnings,
            "change_pct": (c.get("evidence") or {}).get("change_pct"),
            "value_median_20": (c.get("evidence") or {}).get("value_median_20"),
        })
    # Neutral order: alphabetic by symbol. No implied outperformance.
    items.sort(key=lambda x: x["symbol"])
    return JSONResponse({"ok": True, "view": "visual_lab",
                         "notice": analysis.NOTICE, "as_of": report.get("as_of"),
                         "choices": translated["choices"], "items": items,
                         "excluded_count": len(report.get("excluded") or []),
                         "rule_hash": report.get("rule_hash")})


@app.get("/api/analysis")
def api_analysis(
    goal: str = "balanced", horizon: str | None = None,
    risk: str | None = None, score: str | None = None,
    complete: bool | None = None, show_halted: bool | None = None,
    limit: int | None = None, liquidity: str | None = None,
    min_liquidity: int | None = None, cost: str | None = None,
    as_of: str | None = None, watchlist: str | None = None,
):
    """Narrow, beginner-facing review built from the deterministic advisor."""
    try:
        with db.connect() as con:
            result = analysis.build_simple(
                con, goal=goal, horizon=horizon, risk=risk, score=score,
                complete=complete, show_halted=show_halted, limit=limit,
                liquidity=liquidity, min_liquidity=min_liquidity, cost=cost,
                as_of=as_of, watchlist=watchlist)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JSONResponse(result)


def _bourse_symbol(symbol: str) -> str:
    if symbol not in UNIVERSE:
        raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return symbol


@app.get("/api/bourse/flow")
def api_bourse_flow(symbol: str, days: int = 5):
    """Display-only real vs legal money flow for one symbol."""
    return JSONResponse(bourse.flow(_bourse_symbol(symbol), days=days))


@app.get("/api/bourse/book")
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


@app.get("/api/bourse/shareholders")
def api_bourse_shareholders(symbol: str, limit: int = 5):
    return JSONResponse(bourse.shareholders(_bourse_symbol(symbol), limit=limit))


@app.get("/api/bourse/indicators")
def api_bourse_indicators(symbol: str, days: int = 90):
    """Locally computed technical indicators; display-only, never a signal."""
    if symbol in benchmark_view.BENCHMARKS:
        return JSONResponse(benchmark_view.indicators(symbol, days=days))
    return JSONResponse(bourse.indicators(_bourse_symbol(symbol), days=days))


@app.get("/api/bourse/index")
def api_bourse_index(days: int = 120):
    return JSONResponse(bourse.index_history(days=days))


@app.get("/api/bourse/supervisor")
def api_bourse_supervisor(symbol: str, limit: int = 5):
    return JSONResponse(bourse.supervisor(_bourse_symbol(symbol), limit=limit))


@app.get("/api/bourse/corporate-actions")
def api_bourse_corporate(symbol: str | None = None, limit: int = 500):
    if symbol is not None:
        _bourse_symbol(symbol)
    return JSONResponse(corporate.load(symbol=symbol, limit=limit))


@app.post("/api/corporate/sync", dependencies=ADMIN_ONLY)
def api_corporate_sync(payload: dict | None = None):
    wanted = None
    if payload and payload.get("symbols"):
        wanted = [s.strip() for s in payload["symbols"].replace("،", ",").split(",") if s.strip()]
        bad = [s for s in wanted if s not in UNIVERSE]
        if bad:
            raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return JSONResponse(corporate.sync(wanted))


@app.get("/api/forward/status")
def api_forward_status(limit: int = 200):
    with db.connect() as con:
        return JSONResponse(forward.status(con, limit=limit))


@app.get("/api/forward/journal")
def api_forward_journal():
    with db.connect() as con:
        return JSONResponse(forward.status(con)["items"])


@app.get("/api/forward/report")
def api_forward_report():
    with db.connect() as con:
        text = forward.report_markdown(con)
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/forward/tick", dependencies=ADMIN_ONLY)
def api_forward_tick():
    with db.connect() as con:
        return JSONResponse(forward.tick(con))


@app.get("/api/data-refresh/status")
def api_data_refresh_status():
    """Health of the continuous TGJU / daily-bar / 5-minute-bar refresh."""
    from live import data_refresh
    return JSONResponse(data_refresh.status())


@app.post("/api/history/refresh", dependencies=ADMIN_ONLY)
def api_history_refresh(days: int = 60):
    """Top up symbol chart history from the live exchange feed."""
    return JSONResponse(history.refresh_recent(days=days, verbose=False))


@app.get("/api/bourse/status")
def api_bourse_status():
    return JSONResponse(bourse.market_status())


@app.get("/api/bourse/screener")
def api_bourse_screener(preset: str = "gainers", limit: int = 10):
    if preset not in bourse.PRESETS:
        raise HTTPException(status_code=422, detail="preset: invalid")
    try:
        return JSONResponse(bourse.screener(preset=preset, limit=limit))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/bourse/heatmap")
def api_bourse_heatmap():
    return JSONResponse(bourse.heatmap())


@app.get("/api/bourse/watch-flow")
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


@app.get("/api/portfolio")
def api_portfolio(request: Request):
    return JSONResponse(portfolio.evaluate(_profile_of(request)))


@app.get("/api/alerts/check")
def api_alerts_check(request: Request):
    return JSONResponse(portfolio.check_alerts(_profile_of(request)))


@app.get("/api/profile")
def api_profile_get(request: Request):
    return JSONResponse({"ok": True, **_profile_of(request)})


@app.put("/api/profile")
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


@app.get("/api/export/analysis.csv")
def api_export_analysis(
    goal: str = "balanced", horizon: str | None = None,
    risk: str | None = None, score: str | None = None,
    complete: bool | None = None, show_halted: bool | None = None,
    limit: int | None = None, liquidity: str | None = None,
    min_liquidity: int | None = None, cost: str | None = None,
    as_of: str | None = None, watchlist: str | None = None,
):
    try:
        with db.connect() as con:
            dto = analysis.build_simple(
                con, goal=goal, horizon=horizon, risk=risk, score=score,
                complete=complete, show_halted=show_halted, limit=limit,
                liquidity=liquidity, min_liquidity=min_liquidity, cost=cost,
                as_of=as_of, watchlist=watchlist)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _csv_response(export.analysis_csv(dto), "analysis.csv")


@app.get("/api/export/codal.csv")
def api_export_codal(symbols: str | None = None, days: int = 7):
    if not 1 <= days <= 30:
        raise HTTPException(status_code=422, detail="days: must be 1..30")
    dto = codal.fetch_news(symbols=symbols, days=days)
    return _csv_response(export.codal_csv(dto), "codal.csv")


@app.get("/api/export/corporate_actions.csv")
def api_export_corporate_actions(symbol: str | None = None):
    if symbol is not None:
        _bourse_symbol(symbol)
    return _csv_response(export.corporate_csv(corporate.load(symbol=symbol)["items"]),
                         "corporate_actions.csv")


@app.get("/api/export/watchlist.csv")
def api_export_watchlist(request: Request):
    return _csv_response(export.watchlist_csv(_profile_of(request)["watchlist"]),
                         "watchlist.csv")


@app.get("/api/codal/letter")
def api_codal_letter(url: str):
    try:
        return JSONResponse(codal.letter_detail(url))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/codal/news")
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


# ---------------------------------------------------------------------------
# User-authored rules and scripts. All modules are imported lazily so a broken
# artifact store or sandbox can never stop the workbench from starting.
# ---------------------------------------------------------------------------
_FORGED_FIELDS = ("status", "verdict", "evidence", "rule_hash", "source")


def _parse_spec(content: str, fmt: str) -> dict:
    if fmt == "yaml":
        import yaml
        spec = yaml.safe_load(content)
    else:
        spec = json.loads(content)
    if not isinstance(spec, dict):
        raise ValueError("rule content must be an object")  # noqa: TRY004 - API contract uses ValueError
    return spec


def _script_payload(payload: dict) -> tuple[dict, list[str]]:
    """Validate a save/validate payload. Returns (fields, errors)."""
    from live import rules
    from live.sandbox import scan_script

    if not isinstance(payload, dict):
        return {}, ["payload must be an object"]
    errors: list[str] = []
    bad = [k for k in _FORGED_FIELDS if k in payload]
    if bad:
        errors.append("forbidden fields: " + ", ".join(bad))

    fields = {
        "id": payload.get("id"),
        "kind": payload.get("kind"),
        "fmt": payload.get("fmt", "json"),
        "name": payload.get("name") or payload.get("id") or "",
        "content": payload.get("content"),
    }
    if fields["kind"] not in ("python", "dsl"):
        errors.append("kind must be 'python' or 'dsl'")
    if fields["fmt"] not in ("py", "json", "yaml"):
        errors.append("fmt must be 'py', 'json' or 'yaml'")
    if not isinstance(fields["content"], str) or not fields["content"].strip():
        errors.append("content must be a non-empty string")
    if not isinstance(fields["name"], str) or not 1 <= len(fields["name"]) <= 120:
        errors.append("name must be 1..120 characters")

    if not errors:
        if fields["kind"] == "dsl":
            try:
                spec = _parse_spec(fields["content"], fields["fmt"])
            except (ValueError, TypeError) as exc:
                errors.append(f"invalid rule JSON/YAML: {exc}")
            else:
                norm, errs = rules.validate(spec)
                errors.extend(errs)
                if not errs:
                    fields["normalized"] = norm
                    fields["rule_hash"] = rules.rule_hash(norm)
        else:
            errors.extend(scan_script(fields["content"]))
    return fields, errors


def _invalid(errors: list[str]) -> JSONResponse:
    return JSONResponse({"ok": False, "errors": errors}, status_code=422)


def _script_context() -> dict:
    """A small, JSON-safe context for a Python script -- never a path or DB."""
    panel, gold, _ = benchmark._data()
    last = panel["session_date"].max()
    sub = panel[panel["session_date"] == last]
    prices = {str(r.symbol): float(r.close) for r in sub.itertuples()}
    g = gold.dropna()
    return {"session": str(last.date()), "n_symbols": len(prices),
            "prices": prices, "gold_last": float(g.iloc[-1]) if len(g) else None}


@app.get("/api/scripts")
def api_scripts_list(request: Request):
    from live import artifacts
    uid = auth.current_user(request)["user_id"]
    return JSONResponse({
        "items": artifacts.list_artifacts(owner=uid),
        "audit_count": len(artifacts.read_audit(1000, owner=uid)),
        "example": "configs/example_rule.json",
    })


@app.post("/api/scripts/validate")
async def api_scripts_validate(payload: dict):
    fields, errors = _script_payload(payload)
    if errors:
        return _invalid(errors)
    return JSONResponse({
        "ok": True, "errors": [], "kind": fields["kind"],
        "rule_hash": fields.get("rule_hash"),
        "normalized": fields.get("normalized"),
    })


@app.post("/api/scripts/run")
async def api_scripts_run(request: Request, payload: dict):
    """Run a saved artifact (id) or inline source, then append one audit row."""
    from live import artifacts
    from live.sandbox import run as sandbox_run

    if not isinstance(payload, dict):
        return _invalid(["payload must be an object"])
    uid = auth.current_user(request)["user_id"]
    # A saved artifact is referenced by id only. If the editor sent inline
    # content, run that instead even when an id happens to be present.
    aid = payload.get("id") if not payload.get("content") else None
    window = str(payload.get("window", "all"))
    preset = str(payload.get("preset", "settings"))
    if window not in benchmark.WINDOWS or preset not in ("settings", "frozen"):
        return JSONResponse({"ok": False, "error": "invalid window or preset"},
                            status_code=400)

    if aid:
        art = artifacts.get_artifact(str(aid), owner=uid)
        if art is None:
            return JSONResponse({"ok": False, "error": f"unknown script: {aid}"},
                                status_code=400)
        kind, content, fmt = art["kind"], art["content"], art["fmt"]
        name, rh = art.get("name"), art.get("rule_hash")
    else:
        fields, errors = _script_payload(payload)
        if errors:
            return _invalid(errors)
        art = {"id": "inline", "kind": fields["kind"],
               "name": fields["name"], "rule_hash": fields.get("rule_hash")}
        kind, content, fmt = fields["kind"], fields["content"], fields["fmt"]
        name, rh = fields["name"], fields.get("rule_hash")

    summary: dict = {}
    try:
        if kind == "dsl":
            spec = _parse_spec(content, fmt)
            out = benchmark.run_spec(spec, window, preset)
            arm = next(a for a in out["arms"] if a["id"] == "user_rule")
            rh = arm["rule_hash"]
            summary = {k: arm[k] for k in (
                "terminal_gold_wealth", "cagr_vs_gold", "max_drawdown",
                "hit_rate", "trades", "cost_paid")}
            result = {"verdict": "UNVALIDATED", "arm": summary,
                      "window": out["window"], "params": out["params"]}
            ok = True
        else:
            result = sandbox_run(content, context=_script_context())
            ok = bool(result.get("ok"))
            summary = {"result_type": type(result.get("result")).__name__,
                       "stdout_chars": len(result.get("stdout") or ""),
                       "error_type": (result.get("error") or {}).get("type")}
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:                                      # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(exc).__name__}: {exc}"},
                            status_code=500)

    entry = artifacts.append_audit({
        "artifact_id": art.get("id"), "kind": kind, "name": name,
        "rule_hash": rh, "ok": ok, "window": window, "preset": preset,
        "metrics_summary": summary,
    }, owner=uid)
    return JSONResponse({"ok": True, "kind": kind, "rule_hash": rh,
                         "artifact_id": art.get("id"),
                         "result": result, "audit": entry})


@app.get("/api/scripts/audit")
def api_scripts_audit(request: Request, limit: int = 100):
    from live import artifacts
    uid = auth.current_user(request)["user_id"]
    return JSONResponse({"items": artifacts.read_audit(min(1000, max(1, limit)), owner=uid)})


@app.get("/api/trials")
def api_trials(limit: int = 100):
    """Read-only view of the research trial registry."""
    from live import trials
    return JSONResponse({"count": trials.count_trials(),
                         "items": trials.read_trials(limit)})


@app.get("/api/scripts/{aid}")
def api_scripts_get(request: Request, aid: str):
    from live import artifacts
    art = artifacts.get_artifact(aid, owner=auth.current_user(request)["user_id"])
    if art is None:
        return JSONResponse({"error": f"unknown script: {aid}"}, status_code=404)
    return JSONResponse(art)


@app.post("/api/scripts")
async def api_scripts_save(request: Request, payload: dict):
    """Save under the caller's own ids. A taken id needs `overwrite: true`."""
    from live import artifacts
    fields, errors = _script_payload(payload)
    if not errors and not fields["id"]:
        errors = ["شناسه لازم است"]
    if errors:
        return _invalid(errors)
    try:
        meta = artifacts.put_artifact(
            str(fields["id"]), fields["kind"], fields["name"],
            fields["content"], fields["fmt"],
            rule_hash=fields.get("rule_hash"),
            owner=auth.current_user(request)["user_id"],
            overwrite=payload.get("overwrite") is True)
    except artifacts.ArtifactExists:
        return JSONResponse({"ok": False, "exists": True,
                             "errors": ["قاعده ای با این شناسه داری"]}, status_code=409)
    except ValueError as exc:
        return _invalid([str(exc)])
    return JSONResponse({"ok": True, "artifact": meta})


@app.delete("/api/scripts/{aid}")
def api_scripts_delete(request: Request, aid: str):
    from live import artifacts
    if not artifacts.delete_artifact(aid, owner=auth.current_user(request)["user_id"]):
        return JSONResponse({"error": f"unknown script: {aid}"}, status_code=404)
    return JSONResponse({"ok": True, "id": aid})


@app.get("/api/symbols")
def api_symbols():
    return JSONResponse({"symbols": symbol_list()})


@app.get("/api/symbols/{sym}")
def api_symbol(sym: str, candles: int = 400,
               min_confidence: float | None = None):
    d = symbol_detail(sym, candles=max(20, min(1500, candles)),
                      min_confidence=min_confidence)
    if d is None:
        return JSONResponse({"error": f"unknown symbol: {sym}"}, status_code=404)
    return JSONResponse(d)


@app.get("/api/intraday/{sym}")
def api_intraday(sym: str, window: str = "1d"):
    """5-minute candles for the short chart ranges (1h / 1d / 1w)."""
    from datetime import timedelta

    import pandas as pd

    if sym not in set(UNIVERSE) | set(product_universe()):
        return JSONResponse({"error": f"unknown symbol: {sym}"}, status_code=404)
    if window not in {"1h", "1d", "1w"}:
        return JSONResponse({"error": "window must be 1h, 1d or 1w"},
                            status_code=422)
    path = BARS_DIR / f"{sym}.parquet"
    cols = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount"]
    if not path.exists():
        return JSONResponse({"ok": True, "window": window, "candles": [],
                             "as_of": None})
    try:
        frame = pd.read_parquet(path, columns=cols)
    except Exception as exc:                                   # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                            status_code=500)
    if frame.empty:
        return JSONResponse({"ok": True, "window": window, "candles": [],
                             "as_of": None})
    frame = frame.sort_values("DateTime").drop_duplicates(subset=["DateTime"], keep="last")
    last = pd.Timestamp(frame["DateTime"].iloc[-1])
    # Compute 20-bar SMA and Bollinger Bands before slicing so short windows
    # like 1h (12 bars) still receive warm-up history.
    tail_frame = frame.tail(450).copy()
    closes = tail_frame["Close"].astype(float)
    tail_frame["_sma20"] = closes.rolling(20).mean()
    std20 = closes.rolling(20).std()
    tail_frame["_bb_up"] = tail_frame["_sma20"] + 2.0 * std20
    tail_frame["_bb_lo"] = tail_frame["_sma20"] - 2.0 * std20

    if window == "1d":
        sub = tail_frame[tail_frame["DateTime"] >= last.normalize()].tail(400)
    else:
        span = {"1h": timedelta(hours=1), "1w": timedelta(days=7)}[window]
        sub = tail_frame[tail_frame["DateTime"] > last - span].tail(400)
        if window == "1h" and len(sub) < 3:
            same_day = tail_frame[tail_frame["DateTime"] >= last.normalize()]
            if len(same_day) >= 3:
                sub = same_day.tail(12)
    candles = []
    for _, r in sub.iterrows():
        ts = pd.Timestamp(r["DateTime"])
        close = float(r["Close"])
        item = {
            "time": int(ts.value // 1_000_000_000),
            "date": ts.strftime("%Y-%m-%d %H:%M"),
            "open": float(r["Open"]), "high": float(r["High"]),
            "low": float(r["Low"]), "px": close, "close": close,
            "volume": int(r["Volume"]) if pd.notna(r["Volume"]) else 0,
        }
        if pd.notna(r["_sma20"]):
            item["sma20"] = round(float(r["_sma20"]), 2)
        if pd.notna(r["_bb_up"]) and pd.notna(r["_bb_lo"]):
            item["bb_upper"] = round(float(r["_bb_up"]), 2)
            item["bb_lower"] = round(float(r["_bb_lo"]), 2)
        candles.append(item)
    return JSONResponse({"ok": True, "window": window, "as_of": last.isoformat(),
                         "candles": candles,
                         "notice": "کندل های ۵ دقیقه ای؛ آخرین جلسهٔ منتشرشده."})


@app.post("/api/cycle", dependencies=ADMIN_ONLY)
def api_cycle():
    """Force one evaluation — handy for testing without waiting 5 minutes."""
    try:
        with _score_lock:
            _score_cache.update(ts=0.0, df=None, name=None, threshold=None)
        return {"ok": True, "result": engine.cycle(verbose=False)}
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    import asyncio
    try:
        while True:
            await websocket.send_json(overview())
            await asyncio.sleep(5)
    except WebSocketDisconnect:
        return


def main() -> None:
    import uvicorn
    # Local default stays loopback; Compose sets HOST=0.0.0.0.
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"research workbench -> http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
