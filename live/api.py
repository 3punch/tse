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

import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from live import (benchmark, broker, db, engine, explain, history, runtime,
                  scorer, strategies, symbols)
from live.config import HORIZON, POLL_SECONDS, UNIVERSE

STATIC = Path(__file__).parent / "static"
_stop = threading.Event()
_worker: threading.Thread | None = None
# Startup health is surfaced in /api/overview. A backfill failure used to be
# swallowed here because backfill() returns {"ok": False} instead of raising.
_startup: dict = {}

# Scores involve loading a CatBoost model and rebuilding 22 features. Cache
# them briefly so opening 20 symbol tabs does not retrain anything 20 times.
_SCORE_TTL = 60.0
_score_lock = threading.Lock()
_score_cache: dict = {"ts": 0.0, "df": None, "name": None, "threshold": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker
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
    yield
    _stop.set()


app = FastAPI(title="TSE Research Workbench", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _market_status() -> str:
    """Tehran session window, Sat–Wed. Approximate; the UI says so."""
    now = datetime.now()
    if now.weekday() in (3, 4):          # Thu, Fri — weekend
        return "closed"
    hm = now.hour * 60 + now.minute
    return "open" if 9 * 60 <= hm <= 12 * 60 + 30 else "closed"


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
        "scorer_declared": scorer.available(),
        "scorer_actual": actual,
        "scorer_requested": settings["scorer"],
        "rule_hash": scorer.rule_hash(actual),
        "active_strategy": settings["scorer"],
        "sleeve": cfg["sleeve"],
        "horizon": HORIZON,
        "quantile": cfg["quantile"],
        "cost_scenario": cfg["cost_scenario"],
        "rebalance_sessions": cfg["rebalance_sessions"],
        "news_backend": cfg["news_backend"],
        "poll_seconds": POLL_SECONDS,
        "market": _market_status(),
        "startup": dict(_startup),
        "trading_enabled": cfg["trading_enabled"],
        "engine": st,
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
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


def _score_map() -> dict:
    try:
        df, name, thr = _scores()
    except Exception:                                             # noqa: BLE001
        return {}
    if df is None or df.empty:
        return {}
    out = {}
    for i, r in df.reset_index(drop=True).iterrows():
        out[str(r["symbol"])] = {
            "rank": int(i) + 1,
            "score": float(r["score"]),
            "detail": str(r.get("detail", "")),
            "threshold": thr,
            "gate_passed": bool(float(r["score"]) >= thr),
            "scorer": name,
        }
    return out


# ---------------------------------------------------------------------------
# Legacy snapshot — unchanged shape, kept so nothing external breaks
# ---------------------------------------------------------------------------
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
            halted, why = broker._halted(con, r["symbol"])
            prices.append({
                "symbol": r["symbol"], "last": last, "close": r["close"],
                "ref": ref, "change_pct": chg,
                "volume": r["volume"], "trades": r["trade_count"],
                "state": r["state"], "halted": halted, "halt_note": why,
                "trade_date": r["d_even"], "trade_time": r["h_even"],
            })

        decisions = [dict(r) for r in con.execute(
            "SELECT id, decided_at, symbol, score_raw, threshold, action, reason,"
            " gate_passed, sleeve, rule_hash, cost FROM decisions "
            "WHERE action <> 'HOLD' ORDER BY id DESC LIMIT 40")]

        orders = [dict(r) for r in con.execute(
            "SELECT id, created_at, symbol, side, qty, ref_price, status, note "
            "FROM orders ORDER BY id DESC LIMIT 40")]

        events = [dict(r) for r in con.execute(
            "SELECT id, extracted_at, channel, posted_at, event_type, symbol,"
            " direction, confidence, model, symbol_source,"
            " substr(text,1,220) AS text FROM events "
            "ORDER BY id DESC LIMIT 60")]

        meta = _meta(con)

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
    scores = _score_map()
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
            " ORDER BY i.symbol").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            last, ref = d["last"], d["ref"]
            d["change_pct"] = (last / ref - 1) if last and ref else None
            halted, why = broker._halted(con, d["symbol"])
            d["halted"], d["halt_note"] = halted, why
            d["score"] = scores.get(d["symbol"])
            out.append(d)
    return out


def symbol_detail(sym: str, candles: int = 400,
                  min_confidence: float | None = None) -> dict | None:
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
        strict_news = sum(1 for n in news if (n["confidence"] or 0) >= 0.55)

        xchg = [dict(r) for r in con.execute(
            "SELECT event_type, gregorian, jalali, title, description,"
            " old_value, new_value FROM symbol_events WHERE symbol = ?"
            " ORDER BY gregorian DESC LIMIT 60", (sym,))]

        decisions = [dict(r) for r in con.execute(
            "SELECT decided_at, session_date, score_raw, score_cal, threshold,"
            " expected_excess, cost, gate_passed, action, reason, rule_hash"
            " FROM decisions WHERE symbol = ? AND action <> 'HOLD' "
            "ORDER BY id DESC LIMIT 40", (sym,))]

        halted, halt_note = broker._halted(con, sym)
        n_bars = con.execute(
            "SELECT COUNT(*) FROM bars_daily WHERE ins_code = ?", (ins,)).fetchone()[0]

    return {
        "symbol": sym,
        "name": inst["name"],
        "ins_code": ins,
        "quote": quote,
        "halted": halted,
        "halt_note": halt_note,
        "candles": bars,
        "news": news,
        "news_strict": strict_news,
        "news_weak": len(news) - strict_news,
        "exchange_events": xchg,
        "decisions": decisions,
        "score": _score_map().get(sym),
        "coverage": {
            "candles": n_bars,
            "news_headlines": len(news),
            "exchange_events": len(xchg),
            "decisions": len(decisions),
        },
        "attribution_note": (
            "پیوند خبر به نماد فقط برای نمایش است و وارد موتور معامله نمیشود. "
            "منبع و اطمینان هر پیوند در جدول اخبار مشخص شده است."),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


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
        "tunables": explain.enriched_tunables(),
        "frozen": c["frozen"],
        "context": c["context"],
    })


@app.put("/api/config")
async def api_config_put(payload: dict):
    settings, errors = strategies.save_settings(payload or {})
    if errors:
        return JSONResponse({"ok": False, "errors": errors,
                             "settings": settings}, status_code=422)
    # The league is cached on the resolved params; a settings change must
    # invalidate it or the UI would keep showing the old result.
    benchmark.invalidate()
    return {"ok": True, "settings": settings}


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


@app.post("/api/cycle")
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
    print("research workbench -> http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    main()
