"""Continuous market-data refresh for gold, dollar and exchange symbols.

Quotes are refreshed by `engine.loop` every 5 minutes; daily bars, 5-minute
bars and the TGJU series (gold/dollar/coins) previously relied on manual
scripts and went stale. This daemon closes that gap inside the web service, so
a single `docker compose up -d` keeps every tracked series current.

Each source is independent: one failure is recorded but never kills the loop.
The cycle is bounded and idempotent; all writers use atomic writes or INSERT OR
REPLACE, so re-running is safe.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from live import db, history

STATE: dict[str, Any] = {
    "running": False, "last_run": "", "last_error": "", "cycle_n": 0,
    "tgju": {}, "daily": {}, "bars5": {}, "next_run_in_s": 0,
}
_lock = threading.Lock()
_thread: threading.Thread | None = None

TGJU_INTERVAL_S = 1800       # 30 min — TGJU publishes daily closes
DAILY_INTERVAL_S = 1800      # 30 min — official daily bars + today's quote
BARS5_INTERVAL_S = 3600      # 60 min — intraday refresh is request-heavy

TGJU_KEYS = ("geram18", "price_dollar_rl", "sekee", "sekeb", "mesghal",
             "coin_blubber", "gerami", "ons")


def _tgju_dir() -> Path:
    from live.config import ROOT
    return ROOT / "data" / "raw" / "tgju"


def _runtime_tgju_dir() -> Path:
    from live.config import ROOT
    return ROOT / "runtime_config" / "tgju"


def refresh_tgju(*, keys: tuple[str, ...] = TGJU_KEYS,
                 fetch: Callable | None = None) -> dict[str, Any]:
    """Append TGJU indicators to their parquet files. Network failures are per-key."""
    import pandas as pd

    if fetch is None:
        from scripts.fetch_tgju import fetch as fetch
    out: dict[str, Any] = {"ok": True, "updated": [], "failed": []}
    target = _runtime_tgju_dir()
    target.mkdir(parents=True, exist_ok=True)
    source_dir = _tgju_dir()
    for key in keys:
        try:
            df = fetch(key)
            if df is None or df.empty:
                out["failed"].append(f"{key}: no rows")
                continue
            path = target / f"{key}.parquet"
            source = source_dir / f"{key}.parquet"
            if path.exists():
                old = pd.read_parquet(path)
            elif source.exists():
                old = pd.read_parquet(source)
            else:
                old = pd.DataFrame()
            if len(old):
                df = pd.concat([old, df])
                df = df[~df.index.duplicated(keep="last")].sort_index()
            tmp = path.with_suffix(path.suffix + ".tmp")
            df.to_parquet(tmp, engine="pyarrow", compression="zstd")
            tmp.replace(path)
            out["updated"].append({"key": key, "last": str(df.index.max())[:10]})
        except Exception as exc:                                  # noqa: BLE001
            out["failed"].append(f"{key}: {type(exc).__name__}: {exc}")
    out["ok"] = not out["failed"]
    return out


def refresh_daily(*, days: int = 60,
                  fn: Callable | None = None) -> dict[str, Any]:
    """Top up `bars_daily` from the exchange, then include today's quote."""
    fn = fn or (lambda: history.refresh_recent(days=days, verbose=False))
    try:
        out = fn()
        return {"ok": not out.get("failed"), **out}
    except Exception as exc:                                      # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def refresh_bars5(*, workers: int = 6,
                  fn: Callable | None = None) -> dict[str, Any]:
    """Incrementally extend the 5-minute store for all tracked symbols."""
    if fn is None:
        from scripts import refresh_bars

        def fn() -> dict[str, Any]:
            # The container mounts data/ and final_5min/ read-only. Keep the
            # manifest beside other writable runtime state; the parquet writes
            # are also redirected to a writable overlay of the 5-minute store.
            from live.config import ROOT
            manifest = ROOT / "runtime_config" / "refresh_manifest.json"
            src = refresh_bars.BARS_DIR
            dst = ROOT / "runtime_config" / "bars5"
            dst.mkdir(parents=True, exist_ok=True)
            for p in sorted(src.glob("*.parquet")):
                target = dst / p.name
                if not target.exists():
                    target.write_bytes(p.read_bytes())
            return refresh_bars.refresh(
                [p.stem for p in sorted(dst.glob("*.parquet"))],
                bars_dir=dst, workers=workers, manifest_path=manifest)
    try:
        out = fn()
        statuses = out.get("summary", {}).get("statuses", {})
        return {"ok": not statuses.get("error"), **out}
    except Exception as exc:                                      # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def cycle(*, tgju: Callable | None = None, daily: Callable | None = None,
          bars5: Callable | None = None) -> dict[str, Any]:
    """One bounded refresh of all three sources. Injectables keep tests offline."""
    out: dict[str, Any] = {}
    if tgju is not None:
        out["tgju"] = {"ok": True, "updated": [], "failed": []}
        for key in TGJU_KEYS:
            try:
                df = tgju(key)
                out["tgju"]["updated"].append(
                    {"key": key, "last": str(df.index.max())[:10]})
            except Exception as exc:                              # noqa: BLE001
                out["tgju"]["failed"].append(f"{key}: {type(exc).__name__}")
        out["tgju"]["ok"] = not out["tgju"]["failed"]
    else:
        out["tgju"] = refresh_tgju()
    out["daily"] = refresh_daily(fn=daily)
    out["bars5"] = refresh_bars5(fn=bars5)
    with _lock:
        STATE["cycle_n"] += 1
        STATE["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
        STATE["tgju"] = out["tgju"]
        STATE["daily"] = out["daily"]
        STATE["bars5"] = out["bars5"]
        STATE["last_error"] = "; ".join(
            str(x.get("error") or "") for x in out.values()
            if isinstance(x, dict) and not x.get("ok") and x.get("error"))
    return out


def status() -> dict[str, Any]:
    with _lock:
        out = dict(STATE)
    out["running"] = bool(_thread and _thread.is_alive())
    return out


def loop(stop: threading.Event) -> None:
    """Daemon loop: refresh once at startup, then on each source's cadence."""
    with _lock:
        STATE["running"] = True
    next_tgju = next_daily = next_bars5 = 0.0
    # A short initial delay keeps startup fast; quotes are collected in parallel.
    for _ in range(10):
        if stop.is_set():
            break
        stop.wait(1.0)
    while not stop.is_set():
        now = time.monotonic()
        try:
            if now >= next_tgju:
                result = refresh_tgju()
                with _lock:
                    STATE["tgju"] = result
                next_tgju = now + TGJU_INTERVAL_S
            if now >= next_daily:
                result = refresh_daily()
                with _lock:
                    STATE["daily"] = result
                next_daily = now + DAILY_INTERVAL_S
            if now >= next_bars5:
                result = refresh_bars5()
                with _lock:
                    STATE["bars5"] = result
                next_bars5 = now + BARS5_INTERVAL_S
            with _lock:
                STATE["cycle_n"] += 1
                STATE["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S")
        except Exception as exc:                                  # noqa: BLE001
            with _lock:
                STATE["last_error"] = f"{type(exc).__name__}: {exc}"
        with _lock:
            STATE["next_run_in_s"] = max(0, int(min(next_tgju, next_daily, next_bars5) - time.monotonic()))
        for _ in range(30):
            if stop.is_set():
                break
            stop.wait(1.0)
    with _lock:
        STATE["running"] = False


def start(stop: threading.Event) -> threading.Thread | None:
    global _thread
    if _thread and _thread.is_alive():
        return _thread
    _thread = threading.Thread(target=loop, args=(stop,), daemon=True,
                               name="market-data-refresh")
    _thread.start()
    return _thread
