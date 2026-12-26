"""Automatic impact analysis of visible market headlines.

The API starts one daemon that analyses a small batch of unprocessed,
market-linked headlines per cycle. The switch is persisted so the operator can
turn it off (e.g. on a small CPU box), while a fresh install analyses news out
of the box. No ad-hoc background shell is needed.
"""

from __future__ import annotations

import json
import threading
import time

from live import news_impact as NI
from live.config import ROOT

STATE_PATH = ROOT / "runtime_config" / "news_impact_auto.json"
POLL_S = 30
BATCH = 4
DEFAULT = {"enabled": True, "updated_at": "", "last_run": "",
           "last_error": "", "last_fallback": False, "runs": 0, "headlines": 0}

_lock = threading.RLock()
_job_lock = threading.Lock()
_wake = threading.Event()
_thread: threading.Thread | None = None


def load() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad state")
    except (OSError, ValueError):
        data = dict(DEFAULT)
    out = dict(DEFAULT)
    out.update({k: v for k, v in data.items() if k in DEFAULT})
    out["enabled"] = bool(out["enabled"])
    out["last_fallback"] = bool(out["last_fallback"])
    for k in ("runs", "headlines"):
        try:
            out[k] = int(out[k])
        except (TypeError, ValueError):
            out[k] = 0
    return out


def save(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                          encoding="utf-8")


def status() -> dict:
    with _lock:
        state = load()
    state["running"] = bool(_thread and _thread.is_alive())
    try:
        state["analysis"] = NI.status()
    except Exception:                                              # noqa: BLE001
        state["analysis"] = {"ok": False}
    return state


def set_enabled(enabled: bool) -> dict:
    with _lock:
        state = load()
        state["enabled"] = bool(enabled)
        state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save(state)
    if enabled:
        from live import events as E
        if E._OLLAMA_STATE.get("ok") is False:
            E._OLLAMA_STATE["ok"] = None
        _wake.set()
    return status()


def tick() -> dict:
    """One bounded cycle. Never overlaps another cycle."""
    if not _job_lock.acquire(blocking=False):
        return {"skipped": True, "reason": "already running"}
    try:
        state = load()
        if not state["enabled"]:
            return {"skipped": True, "reason": "disabled"}
        # only_linked=True targets headlines actually visible in the news feed
        # (events / news_symbols). With False the worker burned its 30-second
        # cycles on unrelated general news and never reached market headlines.
        result = NI.analyze(limit=BATCH, batch_size=BATCH,
                            only_linked=True)
        with _lock:
            state = load()
            state["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
            state["last_fallback"] = bool(result.get("fallback"))
            state["last_error"] = (
                "" if result.get("ok") and not result.get("fallback")
                else str(result.get("error") or result.get("reason") or
                         result.get("fallback_reason") or "")
            )
            state["runs"] += 1
            state["headlines"] += int(result.get("analyzed") or 0)
            save(state)
        return {"ok": bool(result.get("ok")),
                "analyzed": result.get("analyzed", 0),
                "impacts": result.get("impacts", 0),
                "error": state["last_error"]}
    except Exception as exc:                                       # noqa: BLE001
        with _lock:
            state = load()
            state["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
            state["last_error"] = f"{type(exc).__name__}: {exc}"
            save(state)
        return {"ok": False, "error": state["last_error"]}
    finally:
        _job_lock.release()


def loop(stop: threading.Event) -> None:
    while not stop.is_set():
        _wake.clear()
        if load()["enabled"]:
            tick()
        for _ in range(POLL_S):
            if stop.is_set() or _wake.is_set():
                break
            stop.wait(1.0)


def start(stop: threading.Event) -> threading.Thread | None:
    global _thread
    if _thread and _thread.is_alive():
        return _thread
    _thread = threading.Thread(target=loop, args=(stop,), daemon=True,
                               name="news-impact-auto")
    _thread.start()
    return _thread
