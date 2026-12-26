"""HTTP surface for the timeframe/feature and alert/screener layers.

Kept out of `live/api.py` on purpose: that file is already the biggest module in
the project, and these routes have a different job. They read the local bar store
instead of SQLite, and the alert routes write user rules to a small JSON file.

Routes
------
    GET  /api/bars/{symbol}                 OHLCV on any timeframe
    GET  /api/features/{symbol}             latest indicators + coverage
    GET  /api/features/{symbol}/history     feature series for charting
    GET  /api/screener                      history-based screen
    GET  /api/screener/presets              the questions a user can ask
    GET  /api/market/summary                breadth, regime, liquidity count
    GET  /api/watchlist                     user watchlist with live rows
    PUT  /api/watchlist                     save it
    GET  /api/alerts/rules                  user rules + the kind catalogue
    PUT  /api/alerts/rules                  save rules (validated)
    GET  /api/alerts/evaluate               what would fire right now
    GET  /api/alerts/history                what did fire recently

Every response carries `notice`. Nothing here can place an order or change a
score; the modules it calls have no write path to the trading tables.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from live import alerts as alerts_mod
from live import auth
from live import bars as bars_mod
from live import features_ta as ft
from live import screener as screener_mod
from live import user_store
from live.config import BARS_DIR, ROOT, UNIVERSE, product_universe

router = APIRouter()


def _uid(request: Request | None = None) -> str:
    return auth.current_user(request)["user_id"]

# Env-overridable so tests can point it at tmp_path instead of runtime_config.
WATCHLIST_PATH = Path(os.environ.get(
    "TSE_WATCHLIST_PATH", ROOT / "runtime_config" / "watchlist.json"))
ALERT_RULES_PATH = Path(os.environ.get(
    "TSE_ALERT_RULES_PATH", ROOT / "runtime_config" / "alert_rules.json"))
ALERT_LOG_PATH = Path(os.environ.get(
    "TSE_ALERT_LOG_PATH", ROOT / "runtime_config" / "alert_log.json"))
# The journal module owns the format; this is only where it lives, so a test can
# point the whole feature at tmp_path without touching runtime_config.
JOURNAL_PATH = Path(os.environ.get(
    "TSE_JOURNAL_PATH", ROOT / "runtime_config" / "journal.json"))
NOTES_PATH = Path(os.environ.get(
    "TSE_NOTES_PATH", ROOT / "runtime_config" / "notes.json"))
ALERT_STUDIO_PATH = Path(os.environ.get(
    "TSE_ALERT_STUDIO_PATH", ROOT / "runtime_config" / "alert_studio.json"))

# One lock for every single-user JSON file. Those files are only written by this
# process, so a thread lock is enough; user blobs use a database transaction.
_LOCAL_FILES_LOCK = threading.RLock()


def _update_doc(uid: str, kind: str, default: dict, load_local, save_local, change,
                *, users_db_path: Path | str | None = None):
    """Read-modify-write one user document without losing a concurrent write.

    `change(data)` returns `(new_data, result)`, see `user_store.update_blob`.
    """
    if uid != "local":
        return user_store.update_blob(uid, kind, default, change, path=users_db_path)
    with _LOCAL_FILES_LOCK:
        data = load_local()
        new, result = change(data)
        if new is None:
            return data, result
        save_local(new)
        return new, result


MAX_RULES = 200
MAX_WATCHLIST = 200  # the grown universe is 150+; do not tie a cap to a constant


def _universe() -> list[str]:
    """Symbols the product can serve: frozen UNIVERSE + whatever is stored.

    Kept behind a function because it is read from disk, and a module-level
    snapshot would go stale the moment a refresh writes a new store.
    """
    return product_universe()

NOTICE = ("داده از انبار محلی خوانده می شود و ممکن است کهنه باشد؛ تاریخ هر ردیف "
          "کنارش آمده است. هیچ کدام از این خروجی ها توصیهٔ خرید یا فروش نیست.")
DISCLAIMER = ("ابزار رصد و انضباط شخصی است، نه سرویس سیگنال. سفارش واقعی ثبت "
              "نمی شود و سود تضمین نمی شود.")


# --------------------------------------------------------------------------
# Small file store — atomic, tolerant of a corrupt file
# --------------------------------------------------------------------------
def _read_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return default


def _write_json(path: Path, payload) -> None:
    """Atomic JSON write: a crash must never leave a half-written rule file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _require_symbol(symbol: str) -> str:
    if symbol not in _universe():
        raise HTTPException(status_code=422, detail="symbol: not in the live universe")
    return symbol


def _bars_signature() -> tuple:
    """Fingerprint the store so a refresh invalidates the screener cache.

    A full `screener.build()` folds every 5-minute file into daily bars and
    recomputes ~25 indicators — measured at 50–70 s for 34 symbols. The files
    change rarely, so keying the cache on name/mtime/size makes repeated UI
    calls instant without ever serving a stale row after a data refresh.
    """
    try:
        files = sorted(BARS_DIR.glob("*.parquet"))
        return tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size)
                     for f in files)
    except OSError:
        return ()


@lru_cache(maxsize=8)
def _build_cached(signature: tuple, timeframe: str, band: float):
    """`screener.build` keyed by the store fingerprint, not by wall clock."""
    return screener_mod.build(timeframe=timeframe, band=band)


def _build_rows(timeframe: str, band: float = 0.05):
    return _build_cached(_bars_signature(), timeframe, band)


# --------------------------------------------------------------------------
# Health — registered before the parameterised bar route.
#
# It used to be `/api/bars/health`, which FastAPI matched against
# `/api/bars/{symbol}` and answered 422 "not in the live universe". A literal
# path declared after a parameterised one does not win; declaring it first with a
# name that cannot be a symbol is the fix, and it is checked by a test.
# --------------------------------------------------------------------------
@router.get("/api/market/bars-store")
def api_bars_store_health():
    """Report what the bar store can actually answer right now."""
    bars_dir = bars_mod.BARS_DIR
    files = sorted(bars_dir.glob("*.parquet")) if bars_dir.exists() else []
    newest = max((f.stat().st_mtime for f in files), default=None)
    return JSONResponse({
        "ok": bool(files),
        "bars_dir": str(bars_dir),
        "files": len(files),
        "newest_mtime": (datetime.fromtimestamp(newest).isoformat(timespec="seconds")
                         if newest else None),
        "timeframes": sorted(bars_mod.TIMEFRAMES),
        "universe": len(_universe()),
        "notice": NOTICE,
    })


# --------------------------------------------------------------------------
# Bars and features
# --------------------------------------------------------------------------
@router.get("/api/bars/{symbol}")
def api_bars(symbol: str, timeframe: str = "1d", limit: int = 300):
    _require_symbol(symbol)
    if timeframe not in bars_mod.TIMEFRAMES:
        raise HTTPException(status_code=422,
                            detail=f"timeframe must be one of {sorted(bars_mod.TIMEFRAMES)}")
    limit = max(10, min(2000, int(limit)))
    try:
        df = bars_mod.load(symbol)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no stored bars for this symbol") from exc
    try:
        res = bars_mod.resample(df, timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if res.empty:
        raise HTTPException(status_code=404, detail="no usable bars on this timeframe")
    tail = res.tail(limit)
    return JSONResponse({
        "ok": True, "symbol": symbol, "timeframe": timeframe,
        "bars": bars_mod.to_records(tail),
        "meta": {
            "shown": int(len(tail)), "available": int(len(res)),
            "dropped_untraded": int(res.attrs.get("dropped_untraded", 0)),
            "window": dict(zip(("open", "close", "source"),
                               bars_mod.window_for(df))),
            "notice": NOTICE,
        },
    })


def _feature_frame(symbol: str, timeframe: str):
    df = bars_mod.load(symbol)
    res = bars_mod.resample(df, timeframe)
    if res.empty:
        raise HTTPException(status_code=404, detail="no usable bars on this timeframe")
    return ft.compute(res)


@router.get("/api/features/{symbol}")
def api_features(symbol: str, timeframe: str = "1d"):
    _require_symbol(symbol)
    if timeframe not in bars_mod.TIMEFRAMES:
        raise HTTPException(status_code=422, detail="timeframe: invalid")
    try:
        frame = _feature_frame(symbol, timeframe)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no stored bars for this symbol") from exc
    return JSONResponse({
        "ok": True, "symbol": symbol, "timeframe": timeframe,
        "summary": ft.summary(frame),
        "latest": ft.latest(frame),
        "coverage": ft.coverage(frame),
        "notice": NOTICE,
    })


@router.get("/api/features/{symbol}/history")
def api_features_history(symbol: str, timeframe: str = "1d", limit: int = 250,
                         columns: str | None = None):
    _require_symbol(symbol)
    limit = max(10, min(2000, int(limit)))
    try:
        frame = _feature_frame(symbol, timeframe)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="no stored bars for this symbol") from exc
    wanted = ([c.strip() for c in (columns or "").split(",") if c.strip()]
              or ["Close", "sma20", "sma50", "rsi14", "adx14", "atr_pct",
                  "vol20", "drawdown", "flat_share20"])
    unknown = [c for c in wanted if c not in frame.columns]
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown columns: {unknown}")
    tail = frame.tail(limit)
    series = {}
    for c in wanted:
        vals = tail[c]
        series[c] = [None if _isnan(v) else _round(v) for v in vals]
    return JSONResponse({
        "ok": True, "symbol": symbol, "timeframe": timeframe,
        "dates": [pd_iso(i) for i in tail.index],
        "series": series, "notice": NOTICE,
    })


def _isnan(v) -> bool:
    try:
        return v is None or v != v
    except (TypeError, ValueError):
        return False


def _round(v, digits: int = 6):
    try:
        return round(float(v), digits)
    except (TypeError, ValueError):
        return v


def pd_iso(idx) -> str:
    return str(idx)[:10]


# --------------------------------------------------------------------------
# Screener and market summary
# --------------------------------------------------------------------------
@router.get("/api/screener")
def api_screener(preset: str | None = None, sort: str | None = "ret_20",
                 descending: bool = True, limit: int = 50,
                 max_flat_share: float | None = None,
                 timeframe: str = "1d"):
    rows, failures = _build_rows(timeframe)
    try:
        out = screener_mod.screen(rows, preset=preset, sort=sort,
                                  descending=descending, limit=limit,
                                  max_flat_share=max_flat_share)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out.update({"ok": True, "timeframe": timeframe,
                "failures": failures, "notice": out["notice"]})
    return JSONResponse(out)


@router.get("/api/screener/presets")
def api_screener_presets():
    return JSONResponse({"ok": True, "items": screener_mod.presets(),
                         "sorts": screener_mod.SORTS,
                         "notice": "هر گزینه یک پرسش است، نه یک توصیه."})


@router.get("/api/market/summary")
def api_market_summary(timeframe: str = "1d"):
    rows, failures = _build_rows(timeframe)
    if not rows:
        return JSONResponse({"ok": False, "error": "no rows",
                             "failures": failures, "notice": NOTICE})
    return JSONResponse({
        "ok": True,
        "summary": screener_mod.summary(rows),
        "failures": failures,
        "notice": NOTICE,
        "disclaimer": DISCLAIMER,
    })


# --------------------------------------------------------------------------
# Watchlist
# --------------------------------------------------------------------------
def _load_watchlist() -> list[str]:
    data = _read_json(WATCHLIST_PATH, {"symbols": []})
    raw = data.get("symbols") if isinstance(data, dict) else data
    out = []
    for s in (raw or []):
        s = str(s).strip()
        if s in _universe() and s not in out:
            out.append(s)
    return out[:MAX_WATCHLIST]


@router.get("/api/watchlist")
def api_watchlist_get(request: Request, with_rows: bool = True):
    uid = _uid(request)
    if uid == "local":
        symbols = _load_watchlist()
    else:
        blob = user_store.load_blob(uid, "watchlist", {"symbols": []})
        symbols = [s for s in (blob.get("symbols") or []) if s in _universe()]
    payload = {"ok": True, "symbols": symbols, "notice": NOTICE}
    if with_rows and symbols:
        rows, failures = screener_mod.build(symbols)
        by_symbol = {r["symbol"]: r for r in rows}
        payload["items"] = [by_symbol[s] for s in symbols if s in by_symbol]
        payload["failures"] = failures
    elif with_rows:
        payload["items"] = []
    return JSONResponse(payload)


@router.put("/api/watchlist")
async def api_watchlist_put(request: Request, payload: dict):
    uid = _uid(request)
    raw = payload.get("symbols")
    if not isinstance(raw, list):
        raise HTTPException(status_code=422, detail="symbols: must be a list")
    clean, errors = [], []
    for s in raw:
        s = str(s).strip()
        if s not in _universe():
            errors.append(f"unknown symbol: {s}")
            continue
        if s not in clean:
            clean.append(s)
    if len(clean) > MAX_WATCHLIST:
        raise HTTPException(status_code=422,
                            detail=f"watchlist: at most {MAX_WATCHLIST} symbols")
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors[:5]))
    doc = {"symbols": clean,
           "updated_at": datetime.now().isoformat(timespec="seconds")}
    _update_doc(
        uid, "watchlist", {"symbols": []},
        lambda: _read_json(WATCHLIST_PATH, {"symbols": []}),
        lambda d: _write_json(WATCHLIST_PATH, d),
        lambda _cur: (doc, clean))
    return JSONResponse({"ok": True, "symbols": clean})


def change_watchlist(uid: str, *, add: str | None = None, remove: str | None = None,
                     users_db_path: Path | str | None = None) -> tuple[str, list[str]]:
    """Add or remove one symbol atomically (shared by the bots and the API).

    Returns `(status, symbols)` where status is added/present/unknown/full for
    `add` or removed/absent for `remove`. Unlike a full-list PUT, two concurrent
    `/watch` commands never erase each other.
    """
    def change(data: dict):
        raw = data.get("symbols") if isinstance(data, dict) else []
        cur: list[str] = []
        for s in (raw or []):
            s = str(s).strip()
            if s and s not in cur:
                cur.append(s)
        if add is not None:
            if add not in _universe():
                return None, ("unknown", cur)
            if add in cur:
                return None, ("present", cur)
            if len(cur) >= MAX_WATCHLIST:
                return None, ("full", cur)
            nxt = cur + [add]
            status = "added"
        elif remove is not None:
            if remove not in cur:
                return None, ("absent", cur)
            nxt = [s for s in cur if s != remove]
            status = "removed"
        else:
            return None, ("absent", cur)
        doc = {**data, "symbols": nxt,
               "updated_at": datetime.now().isoformat(timespec="seconds")}
        return doc, (status, nxt)

    _, result = _update_doc(
        uid, "watchlist", {"symbols": []},
        lambda: _read_json(WATCHLIST_PATH, {"symbols": []}),
        lambda d: _write_json(WATCHLIST_PATH, d),
        change, users_db_path=users_db_path)
    return result


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------
def _load_rules(uid: str = "local") -> list[alerts_mod.Rule]:
    if uid == "local":
        data = _read_json(ALERT_RULES_PATH, {"rules": []})
    else:
        data = user_store.load_blob(uid, "alert_rules", {"rules": []})
    raw = data.get("rules") if isinstance(data, dict) else data
    out = []
    for item in (raw or [])[:MAX_RULES]:
        try:
            out.append(alerts_mod.validate(item, _universe()))
        except alerts_mod.RuleError:
            continue                       # a saved rule that no longer validates
    return out


@router.get("/api/alerts/rules")
def api_alert_rules_get(request: Request):
    rules = _load_rules(_uid(request))
    return JSONResponse({
        "ok": True,
        "rules": [r.to_dict() for r in rules],
        "kinds": alerts_mod.catalogue(),
        "notice": ("هشدارها قاعده های خودت را می سنجند. ما هیچ سطح قیمتی "
                   "پیشنهاد نمی کنیم."),
    })


@router.put("/api/alerts/rules")
async def api_alert_rules_put(request: Request, payload: dict):
    uid = _uid(request)
    raw = payload.get("rules")
    if not isinstance(raw, list):
        raise HTTPException(status_code=422, detail="rules: must be a list")
    if len(raw) > MAX_RULES:
        raise HTTPException(status_code=422, detail=f"rules: at most {MAX_RULES}")
    clean, errors = [], []
    for item in raw:
        try:
            clean.append(alerts_mod.validate(item, _universe()).to_dict())
        except alerts_mod.RuleError as exc:
            errors.append(str(exc))
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors[:5]))
    doc = {"rules": clean,
           "updated_at": datetime.now().isoformat(timespec="seconds")}
    if uid == "local":
        _write_json(ALERT_RULES_PATH, doc)
    else:
        user_store.save_blob(uid, "alert_rules", doc)
    return JSONResponse({"ok": True, "count": len(clean)})


def _last_fired(uid: str = "local") -> dict[str, datetime]:
    if uid == "local":
        data = _read_json(ALERT_LOG_PATH, {"fired": {}})
    else:
        data = user_store.load_blob(uid, "alert_log", {"fired": {}, "history": []})
    out: dict[str, datetime] = {}
    for fp, ts in (data.get("fired") or {}).items():
        try:
            out[fp] = datetime.fromisoformat(str(ts))
        except ValueError:
            continue
    return out


def _evaluate_now(uid: str = "local") -> tuple[list[alerts_mod.Alert], list[dict]]:
    rules = _load_rules(uid)
    if not rules:
        return [], []
    symbols = sorted({r.symbol for r in rules})
    rows, failures = screener_mod.build(symbols)
    by_symbol = {r["symbol"]: r for r in rows}
    snaps = {}
    for sym in symbols:
        row = by_symbol.get(sym)
        if row is None:
            continue
        snaps[sym] = {
            "symbol": sym,
            "last": row.get("close"),
            "drawdown": row.get("drawdown"),
            "flat_share20": row.get("flat_share20"),
            "integrity": "ok",
            "stale_days": None,
        }
    fired = alerts_mod.evaluate(rules, snaps, last_fired=_last_fired(uid))
    return fired, failures


def _alert_log_record(uid: str, fired: list, *,
                      users_db_path: Path | str | None = None) -> None:
    """Append fired alerts to the user's log. Shared with the messenger bot."""
    def record(log: dict):
        log.setdefault("fired", {})
        log.setdefault("history", [])
        for a in fired:
            log["fired"][a.fingerprint] = a.fired_at
            log["history"].append(a.to_dict())
        log["history"] = log["history"][-200:]
        return log, None

    empty = {"fired": {}, "history": []}
    _update_doc(uid, "alert_log", empty,
                lambda: _read_json(ALERT_LOG_PATH, empty),
                lambda log: _write_json(ALERT_LOG_PATH, log), record,
                users_db_path=users_db_path)


@router.get("/api/alerts/evaluate")
def api_alert_evaluate(request: Request, persist: bool = False):
    uid = _uid(request)
    fired, failures = _evaluate_now(uid)
    if persist and fired:
        _alert_log_record(uid, fired)
    return JSONResponse({
        "ok": True,
        "items": [a.to_dict() for a in fired],
        "count": len(fired),
        "failures": failures,
        "notice": ("اگر هشداری نیست یعنی هیچ کدام از شرط های خودت برقرار نشده؛ "
                   "این به معنی امن بودن بازار نیست."),
    })


@router.get("/api/alerts/history")
def api_alert_history(request: Request, limit: int = 50):
    uid = _uid(request)
    if uid == "local":
        log = _read_json(ALERT_LOG_PATH, {"history": []})
    else:
        log = user_store.load_blob(uid, "alert_log", {"history": []})
    items = list(log.get("history") or [])[-max(1, min(200, int(limit))):]
    return JSONResponse({"ok": True, "items": list(reversed(items)),
                         "count": len(items)})




# --------------------------------------------------------------------------
# Decision journal
# --------------------------------------------------------------------------
# Declared before any parameterised sibling would be, and on this router rather
# than in api.py, because a literal path added after `/api/bars/{symbol}` is
# swallowed by it (that bug cost a debugging session already).
def _jrn_load(uid: str) -> dict:
    from live import journal as jmod
    if uid == "local":
        return jmod.load(JOURNAL_PATH)
    data = user_store.load_blob(uid, "journal", {"version": 1, "entries": []})
    data.setdefault("version", 1)
    data.setdefault("entries", [])
    data["degraded"] = False
    return data


def _jrn_update(uid: str, change):
    from live import journal as jmod
    return _update_doc(uid, "journal", {"version": 1, "entries": []},
                       lambda: jmod.load(JOURNAL_PATH),
                       lambda data: jmod.save(data, JOURNAL_PATH), change)


def _jrn_resolve(uid: str) -> tuple[dict, dict]:
    """Fill in outcomes. The slow part runs before the write lock is taken."""
    from live import journal as jmod

    done, counts = jmod.resolve(_jrn_load(uid), bars_dir=BARS_DIR)
    if not counts["resolved"]:
        return done, counts
    data, _ = _jrn_update(uid, lambda d: (jmod.merge_resolved(d, done), None))
    return data, counts


@router.get("/api/journal")
def api_journal(request: Request, limit: int = 100):
    """The user's own decisions, with outcomes filled in where measurable."""
    from live import journal as jmod

    data = _jrn_load(_uid(request))
    return JSONResponse({
        "ok": True,
        "summary": jmod.summary(data),
        "degraded": data.get("degraded", False),
        # Stored oldest first, so the limit must cut from the front: the
        # decision just written has to be in the answer.
        "items": (data.get("entries") or [])[-max(1, min(int(limit), 1000)):],
        "actions": jmod.ACTIONS,
        "discipline_tags": jmod.DISCIPLINE_TAGS,
        "notice": jmod.summary(data)["notice"],
    })


@router.post("/api/journal")
def api_journal_add(request: Request, payload: dict | None = None):
    """Record one decision, then fill in any outcomes that became measurable."""
    from live import journal as jmod

    uid = _uid(request)
    try:
        entry = jmod.validate(payload or {}, _universe())
        _, row = _jrn_update(uid, lambda d: jmod.add(d, entry))
    except jmod.JournalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    # Saved first, resolved second: a failure while reading bars must not cost
    # the user the sentence they just wrote.
    data, counts = _jrn_resolve(uid)
    return JSONResponse({"ok": True, "entry": row, "resolved": counts,
                         "summary": jmod.summary(data)})


@router.post("/api/journal/resolve")
def api_journal_resolve(request: Request):
    """Fill in outcomes for every open entry. Safe to call repeatedly."""
    from live import journal as jmod

    data, counts = _jrn_resolve(_uid(request))
    return JSONResponse({"ok": True, "resolved": counts,
                         "summary": jmod.summary(data)})


@router.get("/api/journal/analytics")
def api_journal_analytics(request: Request):
    """Tiltmeter, What-If discipline counterfactual, MAE/MFE, and coin-flip baseline."""
    from live import journal_analytics as ja

    data = _jrn_load(_uid(request))
    return JSONResponse(ja.analytics_bundle(data, bars_dir=BARS_DIR))


@router.post("/api/journal/qa")
def api_journal_qa(request: Request, payload: dict | None = None):
    """Natural-language Q&A grounded strictly in the user's journal records."""
    from live import journal as jmod
    from live import journal_analytics as ja

    body = payload or {}
    data = _jrn_load(_uid(request))
    try:
        out = ja.journal_qa(
            str(body.get("question") or ""),
            data,
            use_llm=bool(body.get("use_llm", True)),
        )
    except jmod.JournalError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse(out)


@router.get("/api/journal/replay/{entry_id}")
def api_journal_replay(request: Request, entry_id: str):
    """Decision replay series + window events for one journal row."""
    from live import journal_analytics as ja

    data = _jrn_load(_uid(request))
    entry = next((e for e in (data.get("entries") or [])
                  if e.get("id") == entry_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="ردیفی با این شناسه نیست")
    return JSONResponse(ja.replay_entry(entry, bars_dir=BARS_DIR))


@router.delete("/api/journal/{entry_id}")
def api_journal_delete(request: Request, entry_id: str):
    """Remove one entry. Deleting history is allowed, silently rewriting is not."""
    from live import journal as jmod

    def drop(data: dict):
        kept = [e for e in (data.get("entries") or []) if e.get("id") != entry_id]
        if len(kept) == len(data.get("entries") or []):
            raise HTTPException(status_code=404, detail="ردیفی با این شناسه نیست")
        return {**data, "entries": kept}, None

    data, _ = _jrn_update(_uid(request), drop)
    return JSONResponse({"ok": True, "deleted": entry_id,
                         "summary": jmod.summary(data)})


# --------------------------------------------------------------------------
# Notes
# --------------------------------------------------------------------------
def _notes_load(uid: str) -> dict:
    from live import notes as nmod
    if uid == "local":
        return nmod.load(NOTES_PATH)
    data = user_store.load_blob(uid, "notes", {"version": 1, "notes": []})
    data.setdefault("version", 1)
    data.setdefault("notes", [])
    data["degraded"] = False
    return data


def _notes_update(uid: str, change):
    from live import notes as nmod
    return _update_doc(uid, "notes", {"version": 1, "notes": []},
                       lambda: nmod.load(NOTES_PATH),
                       lambda data: nmod.save(data, NOTES_PATH), change)


@router.get("/api/notes")
def api_notes_list(request: Request, scope: str | None = None,
                   tag: str | None = None, q: str | None = None,
                   target: str | None = None, limit: int = 500):
    from live import notes as nmod

    data = _notes_load(_uid(request))
    return JSONResponse({
        "ok": True,
        "items": nmod.query(data, scope=scope or "", tag=tag or "",
                            q=q or "", target=target or "", limit=limit),
        "summary": nmod.summary(data),
        "scopes": nmod.SCOPES,
        "degraded": data.get("degraded", False),
        "notice": nmod.summary(data)["notice"],
    })


@router.post("/api/notes")
def api_notes_add(request: Request, payload: dict | None = None):
    from live import notes as nmod

    try:
        data, row = _notes_update(_uid(request), lambda d: nmod.add(d, payload or {}))
    except nmod.NotesError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse({"ok": True, "entry": row, "summary": nmod.summary(data)})


@router.get("/api/notes/export")
def api_notes_export(request: Request):
    data = _notes_load(_uid(request))
    return JSONResponse(
        {k: v for k, v in data.items() if k not in ("degraded", "path")},
        headers={"Content-Disposition": 'attachment; filename="tse-notes.json"'})


@router.patch("/api/notes/{note_id}")
def api_notes_update(request: Request, note_id: str, payload: dict | None = None):
    from live import notes as nmod

    try:
        data, row = _notes_update(_uid(request),
                                  lambda d: nmod.update(d, note_id, payload or {}))
    except nmod.NotesError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse({"ok": True, "entry": row, "summary": nmod.summary(data)})


@router.delete("/api/notes/{note_id}")
def api_notes_delete(request: Request, note_id: str):
    from live import notes as nmod

    def drop(data: dict):
        data, removed = nmod.delete(data, note_id)
        if not removed:
            raise HTTPException(status_code=404, detail="یادداشتی با این شناسه نیست")
        return data, None

    data, _ = _notes_update(_uid(request), drop)
    return JSONResponse({"ok": True, "deleted": note_id,
                         "summary": nmod.summary(data)})


# --------------------------------------------------------------------------
# Smart alert studio
# --------------------------------------------------------------------------
def _studio_user(request: Request | None = None) -> str:
    return _uid(request)


def _studio_load(uid: str) -> dict:
    from live import alert_studio as studio
    if uid == "local":
        return studio.load(ALERT_STUDIO_PATH)
    data = user_store.load_blob(uid, "alert_studio", {"version": 1, "rules": [], "notifications": []})
    data.setdefault("version", 1)
    data.setdefault("rules", [])
    data.setdefault("notifications", [])
    data["degraded"] = False
    return data


def _studio_update(uid: str, change):
    from live import alert_studio as studio

    def with_lists(data: dict):
        data.setdefault("rules", [])
        data.setdefault("notifications", [])
        return change(data)

    return _update_doc(uid, "alert_studio",
                       {"version": 1, "rules": [], "notifications": []},
                       lambda: studio.load(ALERT_STUDIO_PATH),
                       lambda data: studio.save(data, ALERT_STUDIO_PATH), with_lists)


def _studio_fire(uid: str, snaps: dict[str, dict]) -> tuple[dict, list[dict]]:
    """Evaluate the user's rules on `snaps` and store what fired.

    The rules are read again under the write lock, so a rule edited or deleted
    while the snapshots were being built is not brought back. Shared with the bot.
    """
    from live import alert_studio as studio

    def fire(data: dict):
        new, fired = studio.evaluate_rules(
            data, snaps, user_id=uid, today_jalali=_today_jalali(), persist=True)
        return (new if fired else None), fired

    return _studio_update(uid, fire)


def _today_jalali() -> str:
    try:
        import jdatetime
        return jdatetime.date.fromgregorian(date=date.today()).strftime("%Y-%m-%d")
    except Exception:
        return date.today().isoformat()


def _studio_snapshots(symbols: list[str], *, uid: str = "local") -> tuple[dict[str, dict], list[dict]]:
    from live import codal as codal_mod
    from live import fundamentals as fund_mod

    rows, failures = screener_mod.build(sorted(set(symbols)))
    snaps = {r["symbol"]: dict(r) for r in rows if r.get("symbol")}

    # Enrich offline with cached Codal letter age and open journal exit status
    today = date.today()
    codal_age: dict[str, int] = {}
    try:
        disk = codal_mod._load_disk_cache()
        for entry in (disk.values() if isinstance(disk, dict) else []):
            for item in (entry.get("items") or []):
                sym = item.get("symbol")
                pub = str(item.get("published_at") or "")[:10]
                if sym and pub:
                    try:
                        age = (today - date.fromisoformat(pub)).days
                        if age >= 0:
                            codal_age[sym] = min(codal_age.get(sym, 9999), age)
                    except ValueError:
                        pass
    except Exception:
        pass
    try:
        fcache = fund_mod._load_cache()
        for sym, entry in (fcache.items() if isinstance(fcache, dict) else []):
            pub = str((entry.get("letter") or {}).get("published_at") or "")[:10]
            if sym and pub:
                try:
                    age = (today - date.fromisoformat(pub)).days
                    if age >= 0:
                        codal_age[sym] = min(codal_age.get(sym, 9999), age)
                except ValueError:
                    pass
    except Exception:
        pass

    broken_syms: set[str] = set()
    try:
        jdata = _jrn_load(uid)
        for e in (jdata.get("entries") or []):
            if e.get("action") != "buy_paper" or e.get("exit_condition") is None:
                continue
            sym = e.get("symbol")
            snap = snaps.get(sym)
            if e.get("status") == "open" and snap and snap.get("close") is not None:
                if float(snap["close"]) <= float(e["exit_condition"]):
                    broken_syms.add(sym)
    except Exception:
        pass

    for sym, snap in snaps.items():
        if sym in codal_age:
            snap["codal_recent_days"] = codal_age[sym]
        snap["journal_broken"] = sym in broken_syms
    return snaps, failures


@router.post("/api/alert-studio/compile")
def api_studio_compile(payload: dict | None = None):
    from live import alert_studio as studio

    body = payload or {}
    try:
        out = studio.compile_text(
            str(body.get("text") or ""), _universe(),
            today_jalali=_today_jalali(),
            use_llm=bool(body.get("use_llm", True)))
    except studio.AlertStudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse({"ok": True, **out})


@router.get("/api/alert-studio/rules")
def api_studio_rules_get(request: Request):
    from live import alert_studio as studio

    user = _studio_user(request)
    data = _studio_load(user)
    rules = [{**r, "summary": studio.summarize_rule(r)}
             for r in studio.user_rules(data, user)]
    return JSONResponse({
        "ok": True, "rules": rules,
        "summary": studio.summary(data, user),
        "degraded": data.get("degraded", False),
        "notice": "هشدارها فقط در پنل خودت نمایش داده می‌شوند و هیچ سفارشی ثبت نمی‌کنند.",
    })


@router.post("/api/alert-studio/rules")
def api_studio_rules_add(request: Request, payload: dict | None = None):
    from live import alert_studio as studio

    user = _studio_user(request)
    try:
        data, rule = _studio_update(user, lambda d: studio.add_rule(
            d, payload or {}, user_id=user, universe=_universe()))
    except studio.AlertStudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse({"ok": True,
                         "rule": {**rule, "summary": studio.summarize_rule(rule)},
                         "summary": studio.summary(data, user)})


@router.get("/api/alert-studio/notifications")
def api_studio_notifications(request: Request, unread_only: bool = False, limit: int = 100):
    from live import alert_studio as studio

    user = _studio_user(request)
    data = _studio_load(user)
    items = studio.user_notifications(data, user, unread_only=unread_only,
                                      limit=limit)
    return JSONResponse({"ok": True, "items": items,
                         "summary": studio.summary(data, user)})


@router.post("/api/alert-studio/notifications/read")
def api_studio_notifications_read(request: Request, payload: dict | None = None):
    from live import alert_studio as studio

    user = _studio_user(request)
    body = payload or {}
    data, changed = _studio_update(user, lambda d: studio.mark_notifications(
        d, user_id=user, ids=list(body.get("ids") or []),
        all_read=bool(body.get("all"))))
    return JSONResponse({"ok": True, "changed": changed,
                         "summary": studio.summary(data, user)})


def _call_studio_snapshots(symbols: list[str], uid: str) -> tuple[dict[str, dict], list[dict]]:
    import inspect
    if "uid" in inspect.signature(_studio_snapshots).parameters:
        return _studio_snapshots(symbols, uid=uid)
    return _studio_snapshots(symbols)


@router.post("/api/alert-studio/evaluate")
def api_studio_evaluate(request: Request):
    from live import alert_studio as studio

    user = _studio_user(request)
    data = _studio_load(user)
    mine = [r for r in studio.user_rules(data, user) if r.get("enabled", True)]
    if not mine:
        return JSONResponse({"ok": True, "fired": [], "count": 0,
                             "failures": [], "summary": studio.summary(data, user)})
    symbols = sorted({c.get("symbol") for r in mine for c in
                      studio.rule_conditions(r)[1] if c.get("symbol")})
    snaps, failures = _call_studio_snapshots(symbols, user) if symbols else ({}, [])
    data, fired = _studio_fire(user, snaps)
    return JSONResponse({"ok": True, "fired": fired, "count": len(fired),
                         "failures": failures,
                         "summary": studio.summary(data, user)})


@router.post("/api/alert-studio/rules/{rule_id}/test")
def api_studio_rule_test(request: Request, rule_id: str):
    from live import alert_studio as studio

    user = _studio_user(request)
    data = _studio_load(user)
    rule = next((r for r in studio.user_rules(data, user)
                 if r.get("id") == rule_id), None)
    if rule is None:
        raise HTTPException(status_code=404, detail="قاعده‌ای با این شناسه نیست")
    symbols = sorted({c.get("symbol") for c in
                      studio.rule_conditions(rule)[1] if c.get("symbol")})
    snaps, failures = _call_studio_snapshots(symbols, user) if symbols else ({}, [])
    ok, observed = studio.evaluate_rule(rule, snaps, today_jalali=_today_jalali())
    return JSONResponse({"ok": True, "would_fire": ok, "observed": observed,
                         "failures": failures,
                         "summary": studio.summary(data, user)})


@router.patch("/api/alert-studio/rules/{rule_id}")
def api_studio_rule_update(request: Request, rule_id: str, payload: dict | None = None):
    from live import alert_studio as studio

    user = _studio_user(request)
    try:
        data, rule = _studio_update(user, lambda d: studio.update_rule(
            d, rule_id, payload or {}, user_id=user, universe=_universe()))
    except studio.AlertStudioError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse({"ok": True,
                         "rule": {**rule, "summary": studio.summarize_rule(rule)},
                         "summary": studio.summary(data, user)})


@router.delete("/api/alert-studio/rules/{rule_id}")
def api_studio_rule_delete(request: Request, rule_id: str):
    from live import alert_studio as studio

    user = _studio_user(request)

    def drop(data: dict):
        data, removed = studio.delete_rule(data, rule_id, user_id=user)
        if not removed:
            raise HTTPException(status_code=404, detail="قاعده‌ای با این شناسه نیست")
        return data, None

    data, _ = _studio_update(user, drop)
    return JSONResponse({"ok": True, "deleted": rule_id,
                         "summary": studio.summary(data, user)})


def _greg_date(value: str, field: str) -> date:
    """Parse a Gregorian ISO date, refusing anything the calendar cannot answer.

    `date.fromisoformat` happily accepts "1405-09-21", which is a Jalali date a
    user might type by habit and which would silently become the year 1405 CE —
    six centuries before any data. The range check turns that into an error.
    """
    try:
        day = date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422,
                            detail=f"{field} نامعتبر است (YYYY-MM-DD میلادی لازم است): {exc}") from None
    if not 1900 <= day.year <= 2100:
        raise HTTPException(
            status_code=422,
            detail=f"{field} باید تاریخ میلادی باشد؛ {value} خارج از بازهٔ پشتیبانی شده است")
    return day


# --------------------------------------------------------------------------
# Market calendar
# --------------------------------------------------------------------------
# Literal paths only, so this block is safe after the parameterised routes
# above. Nothing here reads or writes the trading tables: a calendar answers
# "could you trade", never "what should you trade".
# Fields the calendar computes for itself. They matter inside the model (the
# UI must not paint a predicted session like a confirmed one) but they are not
# part of the response: a dashboard that shows `certain: false` is exposing its
# own plumbing, not answering the user's question.
_INTERNAL_CELL_KEYS = {"certain", "observed_traded"}


def _cal_cell(cell: dict) -> dict:
    return {k: v for k, v in cell.items() if k not in _INTERNAL_CELL_KEYS}


@router.get("/api/calendar/today")
def api_calendar_today():
    """Is the market open right now, and when does it next open?

    `certain=False` means the answer is a calendar prediction, not something
    the bar store confirms — the UI must label it as such.
    """
    from live import calendar_ir as cal

    return JSONResponse({"ok": True, **cal.get_calendar().today()})


@router.get("/api/calendar/month")
def api_calendar_month(year: int | None = None, month: int | None = None):
    """One Jalali month as a week grid. Defaults to today's Jalali month."""
    from live import calendar_ir as cal

    c = cal.get_calendar()
    today = datetime.now(cal.TEHRAN).date()
    jy, jm, _ = cal.to_jalali(today)
    jy = int(year or jy)
    jm = int(month or jm)
    if not (1390 <= jy <= 1420 and 1 <= jm <= 12):
        raise HTTPException(status_code=422,
                            detail="سال یا ماه جلالی خارج از بازهٔ پشتیبانی شده است")
    weeks = [[_cal_cell(d) for d in week] for week in c.month_grid(jy, jm)]
    return JSONResponse({
        "ok": True,
        "jalali": {"year": jy, "month": jm},
        "title_fa": f"{cal.to_fa_digits(['فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند'][jm - 1])} {cal.to_fa_digits(jy)}",
        "weeks": weeks,
        "counts": {
            "sessions": sum(1 for w in weeks for d in w if not d.get("empty") and d.get("is_session")),
            "holidays": sum(1 for w in weeks for d in w if not d.get("empty") and d.get("reason") == "holiday"),
            "observed_closed": sum(1 for w in weeks for d in w
                                   if not d.get("empty") and d.get("reason") == "observed_closed"),
            "data_gaps": sum(1 for w in weeks for d in w
                             if not d.get("empty") and d.get("reason") == "no_data"),
        },
        "notice": "روزهای آینده پیش بینی تقویم است، نه تأیید بورس.",
    })


@router.get("/api/calendar/sessions")
def api_calendar_sessions(start: str | None = None, end: str | None = None,
                          count: int | None = None):
    """Sessions in a Gregorian date range, or the next `count` from today."""
    from live import calendar_ir as cal

    c = cal.get_calendar()
    if count is not None:
        n = max(1, min(int(count), 250))
        today = datetime.now(cal.TEHRAN).date()
        day, out = today, []
        while len(out) < n and (day - today).days <= 400:
            day += timedelta(days=1)
            st = c.session(day)
            if st.is_session:
                out.append({"date": day.isoformat(),
                            "date_fa": cal.jalali_label(day),
                            "weekday_fa": cal.WEEKDAY_FA[day.weekday()]})
        return JSONResponse({"ok": True, "sessions": out, "count": len(out)})
    s = _greg_date(start, "شروع") if start else date.fromisoformat(str(c.store_first))
    e = _greg_date(end, "پایان") if end else date.fromisoformat(str(c.store_last))
    if e < s:
        raise HTTPException(status_code=422, detail="پایان بازه پیش از شروع آن است")
    if (e - s).days > 3660:
        raise HTTPException(status_code=422, detail="بازه بیش از ۱۰ سال است")
    days = c.sessions_between(s, e)
    return JSONResponse({"ok": True, "start": s.isoformat(), "end": e.isoformat(),
                         "count": len(days),
                         "sessions": [d.isoformat() for d in days]})


@router.get("/api/calendar/holidays")
def api_calendar_holidays(year: int | None = None, limit: int = 400):
    """Known holidays, Jalali-year filter optional. Solar + lunar, dated."""
    from live import calendar_ir as cal

    table = cal.all_holidays()
    if year is not None:
        table = {d: n for d, n in table.items() if cal.to_jalali(d)[0] == int(year)}
    rows = [{"date": d.isoformat(), "date_fa": cal.jalali_label(d),
             "jalali": "-".join(str(x) for x in cal.to_jalali(d)),
             "weekday_fa": cal.WEEKDAY_FA[d.weekday()], "name": n}
            for d, n in sorted(table.items())]
    return JSONResponse({"ok": True, "count": len(rows),
                         "items": rows[:max(1, min(int(limit), 2000))]})


@router.get("/api/calendar/upcoming")
def api_calendar_upcoming(days: int = 120, limit: int = 6):
    """The next official holidays. The question "is anything coming up?"."""
    from live import calendar_ir as cal

    today = datetime.now(cal.TEHRAN).date()
    horizon = today + timedelta(days=max(1, min(int(days), 730)))
    table = cal.all_holidays()
    rows = []
    for day in sorted(d for d in table if today <= d <= horizon):
        rows.append({
            "date": day.isoformat(),
            "date_fa": cal.jalali_label(day),
            "weekday_fa": cal.WEEKDAY_FA[day.weekday()],
            "name": table[day],
            "kind": "lunar" if day.isoformat() in cal.holidays() else "solar",
            "in_days": (day - today).days,
        })
    return JSONResponse({"ok": True, "today": today.isoformat(),
                         "horizon_days": (horizon - today).days,
                         "count": len(rows),
                         "items": rows[:max(1, min(int(limit), 50))]})


@router.get("/api/calendar/plan")
def api_calendar_plan(horizon: int = 10, start: str | None = None):
    """When does a `horizon`-session window actually end?

    A journal entry is measured in trading sessions, but the user plans in
    calendar days. This bridges the two and names the holidays inside the
    window, so "10 sessions" stops being a number they have to count out.
    """
    from live import calendar_ir as cal

    c = cal.get_calendar()
    n = max(1, min(int(horizon), 250))
    now = datetime.now(cal.TEHRAN)
    if start:
        anchor = _greg_date(start, "تاریخ شروع")
        closed_today = False
    else:
        anchor = now.date()
        # Planning "from today" after the bell is wrong: today's session has
        # already printed, so a window cannot start there. Same rule the journal
        # applies to a decision made after the close.
        closed_today = cal.after_close(now)

    can_start_today = c.is_session(anchor) and not (closed_today and not start)
    begin = anchor if can_start_today else c.next_session(anchor)
    if begin is None:
        return JSONResponse({"ok": False, "notice": "جلسهٔ آغازی پیدا نشد."})

    session = begin
    for _ in range(n - 1):
        nxt = c.next_session(session)
        if nxt is None:
            return JSONResponse({"ok": False, "notice": "افق از محدودهٔ تقویم بیرون است."})
        session = nxt

    table = cal.all_holidays()
    inside = [{"date_fa": cal.jalali_label(d), "name": table[d]}
              for d in sorted(table) if begin < d <= session]

    return JSONResponse({
        "ok": True,
        "horizon": n,
        "start": begin.isoformat(),
        "start_fa": cal.jalali_label(begin),
        "start_weekday_fa": cal.WEEKDAY_FA[begin.weekday()],
        "end": session.isoformat(),
        "end_fa": cal.jalali_label(session),
        "end_weekday_fa": cal.WEEKDAY_FA[session.weekday()],
        "calendar_days": (session - begin).days,
        "starts_today": begin == now.date(),
        "holidays": inside,
        "notice": "روزهای آینده پیش بینی تقویم است؛ تعطیلی اضطراری را شامل نمی شود.",
    })


@router.get("/api/calendar/audit")
def api_calendar_audit():
    """How well the calendar matches the record — the honesty endpoint.

    Reports predicted-vs-observed agreement over the store window, both kinds
    of disagreement, and the unexplained closures. This is deliberately public:
    a calendar that hides its error rate is indistinguishable from a guess.
    """
    from live import calendar_ir as cal

    rec = cal.observed()
    if not rec:
        return JSONResponse({"ok": False, "degraded": True,
                             "notice": "تقویم مشاهده شده ساخته نشده است."})
    summary = rec.get("summary") or {}
    unexplained = (rec.get("unexplained_closures") or [])[:60]
    unexplained_fa = []
    for iso in unexplained:
        try:
            day = date.fromisoformat(str(iso))
            unexplained_fa.append({"date": str(iso),
                                   "date_fa": cal.jalali_label(day)})
        except ValueError:
            unexplained_fa.append({"date": str(iso), "date_fa": str(iso)})
    open_on_holiday = rec.get("open_on_holiday") or {}
    open_fa = []
    for iso, note in sorted(open_on_holiday.items()):
        try:
            day = date.fromisoformat(str(iso))
            label = cal.jalali_label(day)
        except ValueError:
            label = str(iso)
        open_fa.append({"date": str(iso), "date_fa": label, "note": str(note)})
    return JSONResponse({
        "ok": True,
        "coverage": {"first": rec.get("first"), "last": rec.get("last"),
                     "symbols": rec.get("symbols"), "quorum": rec.get("quorum")},
        "summary": summary,
        "unexplained_closures": unexplained,
        "unexplained_closures_fa": unexplained_fa,
        "open_on_holiday": open_on_holiday,
        "open_on_holiday_fa": open_fa,
        "notice": ("تقویم فقط می گوید روز می تواند باز باشد؛ تعطیلی های "
                   "داغ دار و اضطراری در داده دیده می شود، نه در تقویم."),
    })


# --------------------------------------------------------------------------
# Capital increases
# --------------------------------------------------------------------------
# A capital increase is not a loss, but in an unadjusted series it reads as one.
# Measured on the store: 133 splits detected, plus 64 unexplained candidates
# after the volume gate (of the raw 132, 68 were ordinary slides on ordinary
# volume; 56 of the 64 survivors carry a volume ratio >= 2x their baseline).
# فملی's 12.5% increase turns a genuine +1.33% into a reported -11.94% for a
# window that spans it. The routes expose what was detected and what could not
# be; every row carries `vol_ratio` (None = unverified, never 0).
@router.get("/api/capital-actions")
def api_capital_actions(symbol: str | None = None, limit: int = 200):
    """Detected capital increases, with the ones we could not read kept apart."""
    from live import capital_actions as ca
    from live import journal as jmod

    symbols = [symbol] if symbol else _universe()
    items, unknown = [], []
    for sym in symbols:
        try:
            closes, moves = jmod._adjusted_closes(BARS_DIR, sym)
        except Exception:                                        # noqa: BLE001
            continue
        for move in moves:
            row = {"symbol": sym, **move.as_dict()}
            (items if move.is_split else unknown).append(row)

    items.sort(key=lambda r: r["session"], reverse=True)
    unknown.sort(key=lambda r: r["session"], reverse=True)
    return JSONResponse({
        "ok": True,
        "counts": {
            "detected": len(items) + len(unknown),
            "splits": len(items),
            "unexplained": len(unknown),
            "symbols": len({r["symbol"] for r in items + unknown}),
        },
        "items": items[:max(1, min(int(limit), 1000))],
        "unexplained": unknown[:max(1, min(int(limit), 1000))],
        "notice": ca.summary([])["notice"],
    })


@router.get("/api/capital-actions/{symbol}")
def api_capital_actions_symbol(symbol: str, limit: int = 50):
    """One symbol's history, plus whether its series is comparable over time."""
    from live import capital_actions as ca
    from live import journal as jmod

    sym = _require_symbol(symbol)
    closes, moves = jmod._adjusted_closes(BARS_DIR, sym)
    if not closes:
        raise HTTPException(status_code=404, detail="داده ای برای این نماد نیست")
    splits = [m for m in moves if m.is_split]
    return JSONResponse({
        "ok": True,
        "symbol": sym,
        "sessions": len(closes),
        "first": closes[0][0],
        "last": closes[-1][0],
        "splits": [m.as_dict() for m in splits[:max(1, min(int(limit), 200))]],
        "unexplained": [m.as_dict() for m in moves if not m.is_split][:20],
        "comparable": len(splits) == 0,
        "notice": (
            "قیمت های این نماد در طول زمان قابل مقایسه نیستند مگر با تعدیل افزایش سرمایه."
            if splits else
            "هیچ افزایش سرمایه ای در این بازه تشخیص داده نشد؛ قیمت ها قابل مقایسه اند."
        ),
    })


# --------------------------------------------------------------------------
# Fundamentals: EPS and forward P/E from Codal forecast letters
#
# Display-only, like everything else here: the numbers are read from the
# «پیش بینی درآمد هر سهم» letters and divided into the last close. A missing
# or loss-making EPS yields `pe: null` with a reason, never an invented ratio.
# `live/fundamentals.py` owns the fetch, the cache and the time budget.
# --------------------------------------------------------------------------
@router.get("/api/fundamentals")
def api_fundamentals(symbols: str | None = None, days: int = 400):
    """EPS/P-E for the requested symbols (default: the first 12 of UNIVERSE)."""
    from live import fundamentals as fund

    try:
        payload = fund.fetch(symbols=symbols, days=days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(payload)


# --------------------------------------------------------------------------
# Breadth and the self-built composite index
#
# `/api/market/summary` above already reports advances/declines, but it is
# built from the parquet feature pipeline (~7 s) and therefore has no history.
# These routes read `bars_daily` instead: one indexed query, and a session
# series that can be charted. Both answer from the same constellation of
# symbols, and both name it.
# --------------------------------------------------------------------------
def _breadth_conn():
    from live import db
    return db.connect()


@router.get("/api/market/breadth")
def api_market_breadth(sessions: int = 60, band: float = 0.05):
    """Advance/decline cross-section for the last N sessions."""
    from live import breadth as breadth_mod

    con = _breadth_conn()
    try:
        return JSONResponse(breadth_mod.breadth_series(
            con, sessions=max(1, min(int(sessions), 500)), band=band))
    finally:
        con.close()


@router.get("/api/market/breadth/latest")
def api_market_breadth_latest(band: float = 0.05):
    """The most recent session's breadth, for a header badge."""
    from live import breadth as breadth_mod

    con = _breadth_conn()
    try:
        return JSONResponse(breadth_mod.latest(con, band=band))
    finally:
        con.close()


@router.get("/api/market/composite")
def api_market_composite(sessions: int = 250, band: float = 0.05):
    """Equal-weight chain-linked index of our own constituents.

    Not شاخص کل: that needs a licensed feed. The payload says so in `notice`
    and `weighting`, and carries no field named after the official index, so a
    caller cannot mistake one for the other.
    """
    from live import breadth as breadth_mod

    con = _breadth_conn()
    try:
        return JSONResponse(breadth_mod.composite_index(
            con, sessions=max(2, min(int(sessions), 1200)), band=band))
    finally:
        con.close()


@router.get("/api/market/cross-asset")
def api_market_cross_asset(sessions: int = 120):
    """Normalized base=100 comparison: stock composite, gold ETF, gold 18K, USD."""
    from live import market_insights as mi

    con = _breadth_conn()
    try:
        return JSONResponse(mi.cross_asset(sessions=sessions, con=con))
    finally:
        con.close()


@router.get("/api/market/snapshot/{symbol}")
def api_market_snapshot(symbol: str):
    """Transparent 5-axis descriptive snapshot for one symbol."""
    from live import market_insights as mi

    sym = _require_symbol(symbol)
    con = _breadth_conn()
    try:
        out = mi.symbol_snapshot(sym, con=con, bars_dir=BARS_DIR)
    finally:
        con.close()
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail=out.get("error") or "داده ای نیست")
    return JSONResponse(out)
