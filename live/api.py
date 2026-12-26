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
import logging
import math
import os
import threading
import time
from contextlib import asynccontextmanager
from hashlib import sha256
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
    bale,
    benchmark,
    telegram,
    benchmark_view,
    broker,
    corporate,
    codal,  # noqa: F401  (re-exported: tests patch api.codal.* for the moved routes)
    db,
    engine,
    events,
    explain,
    forward,
    history,
    llm_agent,
    logging_setup,
    news_impact_auto,
    product,
    profiles,
    runtime,
    scorer,
    strategies,
    symbols,
    system_status,
)
from live.config import (BARS_DIR, HORIZON, POLL_SECONDS,
                         UNIVERSE, product_universe)

STATIC = Path(__file__).parent / "static"
log = logging.getLogger(__name__)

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
        log.warning("warmup scoring unavailable: %s: %s", type(e).__name__, e)


def _forward_loop(stop: threading.Event, seconds: int = 21600) -> None:
    """Forward-test cycle. Cadence and the decision window live in forward.py."""
    while not stop.is_set():
        try:
            with db.connect() as con:
                forward.tick(con)
        except Exception as e:                                    # noqa: BLE001
            log.warning("forward cycle failed: %s: %s", type(e).__name__, e)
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
    logging_setup.configure()
    auth.validate_runtime_config()
    db.init()
    _startup.clear()
    # Backfill on startup so a fresh checkout still gets full charts. Both
    # helpers report failure by return value, so check `ok` explicitly.
    try:
        res = history.backfill(verbose=False)
        _startup["backfill"] = res
        if not res.get("ok"):
            log.error("startup backfill failed: %s missing=%s remaining=%s",
                  res.get('error'), res.get('missing'), res.get('missing_after'))
    except Exception as e:                                        # noqa: BLE001
        _startup["backfill"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        log.error("startup backfill error: %s: %s", type(e).__name__, e)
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
        log.error("startup symbol-link rebuild failed: %s: %s", type(e).__name__, e)
    # Background workers can be disabled here when they run as separate
    # processes (split deployment; see docker-compose `collector` service and
    # README). Defaults preserve the single-process behaviour exactly.
    if os.environ.get("TSE_ENGINE_WORKER", "1") == "1":
        _worker = threading.Thread(target=engine.loop, args=(_stop,), daemon=True)
        _worker.start()
    if os.environ.get("TSE_FORWARD_WORKER", "1") == "1":
        _forward_worker = threading.Thread(target=_forward_loop, args=(_stop,), daemon=True)
        _forward_worker.start()
    threading.Thread(target=_warmup_scores, daemon=True).start()
    if os.environ.get("TSE_BACKGROUND_WORKERS", "1") == "1":
        events.start_keepalive(_stop)
        from live import data_refresh
        data_refresh.start(_stop)
        bale.start(_stop)
        telegram.start(_stop)
    # News-impact auto analysis is independent of the other background workers:
    # it is cheap, sleeps until enabled, and is the engine behind the UI toggle
    # and the "re-analyse" retry path. Never gate it on TSE_BACKGROUND_WORKERS.
    news_impact_auto.start(_stop)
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
from live.api_config import router as config_router            # noqa: E402
from live.api_market import router as market_router            # noqa: E402
from live.api_scripts import router as scripts_router          # noqa: E402

app.include_router(features_router)
app.include_router(arbitrage_router)
app.include_router(bale_router)
app.include_router(telegram_router)
app.include_router(news_impact_router)
app.include_router(labs_router)
app.include_router(tts_router)
app.include_router(config_router)
app.include_router(market_router)
app.include_router(scripts_router)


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
        log.warning("health: trading state unavailable: %s", type(exc).__name__)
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


@app.get("/api/system/status")
def api_system_status():
    """Operational checklist (DB, freshness, Ollama, workers, backups).

    Distinct from /api/health, which stays dependency-free for Docker
    probes. Each subsystem is reported independently; see
    live/system_status.py.
    """
    try:
        return JSONResponse(system_status.build_status())
    except Exception as exc:                                # noqa: BLE001
        log.warning("system status failed: %s: %s", type(exc).__name__, exc)
        return JSONResponse(
            {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
            status_code=500)


@app.get("/api/overview")
def api_overview(request: Request):
    payload = overview()
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    etag = '"' + sha256(body.encode("utf-8")).hexdigest()[:32] + '"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return JSONResponse(payload, headers={"ETag": etag})


@app.get("/api/strategies")
def api_strategies():
    c = strategies.catalogue()
    c["strategies"] = explain.enriched_strategies()
    return JSONResponse(c)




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
