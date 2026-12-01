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
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from live import (
    advisor,
    benchmark,
    broker,
    db,
    engine,
    events,
    explain,
    history,
    llm_agent,
    product,
    runtime,
    scorer,
    strategies,
    symbols,
)
from live.config import HORIZON, NEW_SYMBOLS, POLL_SECONDS, RESEARCH_UNIVERSE, UNIVERSE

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
    yield
    _stop.set()


app = FastAPI(title="TSE Research Workbench", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/api/health")
def api_health():
    """Process health only: no DB, scorer, model or network call.

    /api/overview loads the h3 scorer and can take ~10 s on a cold start,
    which made Docker mark a healthy process as unhealthy. Use this for probes.
    """
    return {"ok": True, "service": "web", "trading_enabled": False}


TEHRAN_TZ = ZoneInfo("Asia/Tehran")


def _market_status(at: datetime | None = None) -> str:
    """Tehran session window, Sat–Wed. Approximate; the UI says so.

    Never use the host clock directly: inside Docker it is usually UTC, which
    made the UI report the wrong market state for several hours every day.
    """
    now = (at or datetime.now(TEHRAN_TZ)).astimezone(TEHRAN_TZ)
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


def _score_map() -> dict:
    try:
        df, name, thr = _scores()
    except Exception:                                             # noqa: BLE001
        return {}
    if df is None or df.empty:
        return {}
    out = {}
    safe_thr = float(thr) if math.isfinite(float(thr)) else 0.0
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
            " gate_passed, sleeve, rule_hash, cost, llm_event, llm_veto FROM decisions "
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
            " expected_excess, cost, gate_passed, action, reason, rule_hash,"
            " llm_event, llm_veto"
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
    return FileResponse(STATIC / "product.html")


@app.get("/product")
def product_index():
    return FileResponse(STATIC / "product.html")


@app.get("/workbench")
def workbench_index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/product")
def api_product_info():
    return JSONResponse(product.product_info())


@app.post("/api/product/profile")
async def api_product_profile(payload: dict):
    profile, errors = product.save_profile(payload or {})
    if errors:
        return JSONResponse({"ok": False, "errors": errors,
                             "profile": profile}, status_code=422)
    return {"ok": True, "profile": profile}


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
        "tunables": explain.enriched_tunables(),
        "goals": strategies.GOALS,
        "universes": {
            "research": RESEARCH_UNIVERSE,
            "new": NEW_SYMBOLS,
            "live": UNIVERSE,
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
):
    patch = {}
    if universe is not None:
        patch["universe_mode"] = universe
    if horizon is not None:
        patch["horizon_sessions"] = horizon
    if scorer_name is not None:
        patch["scorer"] = scorer_name
    if max_candidates is not None:
        patch["max_candidates"] = max_candidates
    if as_of is not None:
        patch["as_of"] = as_of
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


@app.post("/api/advisor/core/save")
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
def api_scripts_list():
    from live import artifacts
    return JSONResponse({
        "items": artifacts.list_artifacts(),
        "audit_count": len(artifacts.read_audit(1000)),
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
async def api_scripts_run(payload: dict):
    """Run a saved artifact (id) or inline source, then append one audit row."""
    from live import artifacts
    from live.sandbox import run as sandbox_run

    if not isinstance(payload, dict):
        return _invalid(["payload must be an object"])
    # A saved artifact is referenced by id only. If the editor sent inline
    # content, run that instead even when an id happens to be present.
    aid = payload.get("id") if not payload.get("content") else None
    window = str(payload.get("window", "all"))
    preset = str(payload.get("preset", "settings"))
    if window not in benchmark.WINDOWS or preset not in ("settings", "frozen"):
        return JSONResponse({"ok": False, "error": "invalid window or preset"},
                            status_code=400)

    if aid:
        art = artifacts.get_artifact(str(aid))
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
    })
    return JSONResponse({"ok": True, "kind": kind, "rule_hash": rh,
                         "artifact_id": art.get("id"),
                         "result": result, "audit": entry})


@app.get("/api/scripts/audit")
def api_scripts_audit(limit: int = 100):
    from live import artifacts
    return JSONResponse({"items": artifacts.read_audit(min(1000, max(1, limit)))})


@app.get("/api/trials")
def api_trials(limit: int = 100):
    """Read-only view of the research trial registry."""
    from live import trials
    return JSONResponse({"count": trials.count_trials(),
                         "items": trials.read_trials(limit)})


@app.get("/api/scripts/{aid}")
def api_scripts_get(aid: str):
    from live import artifacts
    art = artifacts.get_artifact(aid)
    if art is None:
        return JSONResponse({"error": f"unknown script: {aid}"}, status_code=404)
    return JSONResponse(art)


@app.post("/api/scripts")
async def api_scripts_save(payload: dict):
    from live import artifacts
    fields, errors = _script_payload(payload)
    if errors:
        return _invalid(errors)
    try:
        meta = artifacts.put_artifact(
            str(fields["id"]), fields["kind"], fields["name"],
            fields["content"], fields["fmt"],
            rule_hash=fields.get("rule_hash"))
    except ValueError as exc:
        return _invalid([str(exc)])
    return JSONResponse({"ok": True, "artifact": meta})


@app.delete("/api/scripts/{aid}")
def api_scripts_delete(aid: str):
    from live import artifacts
    if not artifacts.delete_artifact(aid):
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
    # Local default stays loopback; Compose sets HOST=0.0.0.0.
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"research workbench -> http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
