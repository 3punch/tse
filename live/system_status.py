"""Operational status snapshot for the setup/health panel (see README).

``/api/health`` stays intentionally dumb (process liveness for Docker).
This module backs ``GET /api/system/status``: database integrity, data
freshness, Ollama reachability (cached, short timeout), which background
workers are embedded in the web process, the latest runtime backup and the
universe-expansion candidate queue. Every check is defensive — a failing
subsystem reports ``ok: False`` with the exception *type* only, never a
stack trace or a path with secrets in it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime

from live import auth
from live.config import ROOT

log = logging.getLogger(__name__)

_OLLAMA_TTL_S = 30.0
_ollama_lock = threading.Lock()
_ollama_cache: dict = {"ts": 0.0, "ok": False, "detail": "not probed yet"}


def _flag(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default) == "1"


def _scalar(con, sql: str):
    try:
        row = con.execute(sql).fetchone()
        return row[0] if row else None
    except Exception:                                        # noqa: BLE001
        return None


def ollama_probe(*, force: bool = False) -> dict:
    """Cached reachability probe for the local Ollama service.

    The news pipeline degrades to a deterministic Persian rule layer when
    Ollama is absent, so ``ok: False`` here is informational, not fatal.
    """
    now = time.monotonic()
    with _ollama_lock:
        if not force and now - _ollama_cache["ts"] < _OLLAMA_TTL_S:
            return dict(_ollama_cache, cached=True)
    url = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    result: dict = {"ts": now, "ok": False, "detail": "unreachable"}
    try:
        with urllib.request.urlopen(url + "/api/tags", timeout=2) as resp:  # noqa: S310 (operator-configured URL)
            resp.read(256)
        result.update(ok=True, detail="reachable")
    except urllib.error.HTTPError as exc:
        result["detail"] = f"http {exc.code}"
    except Exception as exc:                                 # noqa: BLE001
        result["detail"] = type(exc).__name__
    with _ollama_lock:
        _ollama_cache.update(result)
    return dict(result, cached=False)


def _database_checks(con) -> dict:
    integrity = _scalar(con, "PRAGMA quick_check")
    return {
        "ok": integrity == "ok",
        "integrity": integrity,
        "instruments": _scalar(con, "SELECT COUNT(*) FROM instruments"),
        "quotes": _scalar(con, "SELECT COUNT(*) FROM quotes"),
        "bars_daily": _scalar(con, "SELECT COUNT(*) FROM bars_daily"),
        "latest_bar_date": _scalar(con, "SELECT MAX(d_even) FROM bars_daily"),
        "latest_quote_date": _scalar(con, "SELECT MAX(d_even) FROM quotes"),
        "last_collect_at": _scalar(
            con, "SELECT started_at FROM collect_log ORDER BY id DESC LIMIT 1"),
    }


def _freshness(con) -> dict:
    try:
        from live import scorer
        return dict(scorer.price_freshness(con))
    except Exception as exc:                                 # noqa: BLE001
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def _workers() -> dict:
    state: dict = {}
    try:
        from live import engine
        raw = engine.state()
        state = {k: raw.get(k) for k in
                 ("running", "last_cycle", "cycle_n", "last_error")}
    except Exception as exc:                                 # noqa: BLE001
        state = {"error": type(exc).__name__}
    return {
        "engine_thread": _flag("TSE_ENGINE_WORKER"),
        "forward_thread": _flag("TSE_FORWARD_WORKER"),
        "background_workers": _flag("TSE_BACKGROUND_WORKERS"),
        "engine_collects_quotes": _flag("TSE_ENGINE_COLLECT"),
        "engine_state": state,
    }


def _candidate_queue() -> dict:
    path = ROOT / "configs" / "candidate_symbols.json"
    if not path.exists():
        return {"exists": False, "count": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            count = len(data)
        elif isinstance(data, dict):
            items = data.get("candidates") or data.get("symbols") or []
            count = len(items) if isinstance(items, list) else len(data)
        else:
            count = None
        return {"exists": True, "count": count}
    except Exception as exc:                                 # noqa: BLE001
        return {"exists": True, "count": None, "error": type(exc).__name__}


def _backups() -> dict:
    directory = ROOT / "backups"
    if not directory.is_dir():
        return {"exists": False, "latest_at": None, "age_hours": None}
    files = [p for p in directory.iterdir() if p.is_file()]
    if not files:
        return {"exists": True, "latest_at": None, "age_hours": None}
    newest = max(files, key=lambda p: p.stat().st_mtime)
    mtime = datetime.fromtimestamp(newest.stat().st_mtime, UTC)
    return {
        "exists": True,
        "latest_at": mtime.isoformat(timespec="seconds"),
        "age_hours": round((datetime.now(UTC) - mtime).total_seconds() / 3600, 1),
    }


def _asset_version() -> str | None:
    try:
        text = (ROOT / "live" / "static" / "sw.js").read_text(encoding="utf-8")
        match = re.search(r"VERSION\s*=\s*'([^']+)'", text)
        return match.group(1) if match else None
    except Exception:                                        # noqa: BLE001
        return None


def _build(con) -> dict:
    database = _database_checks(con)
    return {
        "ok": bool(database["ok"]),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "asset_version": _asset_version(),
        "database": database,
        "data_freshness": _freshness(con),
        "ollama": {k: v for k, v in ollama_probe().items() if k != "ts"},
        "workers": _workers(),
        "auth": {"enabled": auth.ENABLED, "multi_user": auth.MULTI_USER,
                 "cookie_secure": auth.COOKIE_SECURE},
        "universe_candidates": _candidate_queue(),
        "backups": _backups(),
    }


def build_status(con=None) -> dict:
    """Status dict; opens its own DB connection when none is supplied."""
    if con is not None:
        return _build(con)
    from live import db
    with db.connect() as own:
        return _build(own)
