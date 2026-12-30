"""Public read-only demo API for showing the project to a client.

Serves a single compact JSON snapshot over SQLite read-only connections. No
authentication, no writes, no admin paths, no secrets, no order path. Put this
service alone behind a free Cloudflare Tunnel and point the Vercel static demo
at it.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from live.config import BENCHMARKS, ROOT

DB_PATH = Path(os.environ.get("TSE_DB_PATH", ROOT / "runtime_db" / "paper.db"))
SCHEDULE_PATH = ROOT / "runtime_config" / "market_schedule.json"
AUTO_PATH = ROOT / "runtime_config" / "news_impact_auto.json"
NOTICE = (
    "نسخهٔ نمایشی فقطخواندنی: داده ها از اجرای محلی پروژه خوانده می شوند و "
    "شامل هیچ توصیه خرید یا فروش نیست."
)

app = FastAPI(title="TSE read-only demo", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.environ.get(
        "TSE_DEMO_ORIGIN", "*").split(",") if o.strip()] or ["*"],
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Content-Type"],
)


def _ro() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def _json_read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _symbols(con: sqlite3.Connection) -> list[dict]:
    from live import profiles

    rows = con.execute(
        "SELECT i.symbol, i.name, q.last, q.ref, q.close, q.d_even, q.state"
        " FROM instruments i"
        " LEFT JOIN quotes q ON q.ins_code = i.ins_code AND q.id ="
        "  (SELECT id FROM quotes WHERE ins_code = i.ins_code"
        "   ORDER BY d_even DESC, h_even DESC LIMIT 1)"
        " ORDER BY i.symbol"
    ).fetchall()
    out = []
    for r in rows:
        last, ref = r["last"], r["ref"]
        out.append({
            "symbol": r["symbol"],
            "name": r["name"] or r["symbol"],
            "sector": profiles.get(r["symbol"]).get("sector") or "",
            "last": last,
            "change_pct": round((last / ref - 1) * 100, 2) if last and ref else None,
            "as_of": str(r["d_even"] or ""),
        })
    return out


def _news(con: sqlite3.Connection) -> list[dict]:
    try:
        rows = con.execute(
            "SELECT ni.channel, ni.message_id, ni.symbol, ni.direction,"
            " ni.magnitude, ni.confidence, ni.reason, ni.model,"
            " n.posted_at, substr(n.text, 1, 240) AS text"
            " FROM news_impact ni"
            " LEFT JOIN news_raw n"
            "  ON n.channel=ni.channel AND n.message_id=ni.message_id"
            " WHERE ni.source='model'"
            " ORDER BY COALESCE(n.id, 0) DESC LIMIT 30"
        ).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def _benchmarks() -> dict:
    from live import benchmark_view, profiles

    out = {}
    for sym in BENCHMARKS:
        try:
            q = benchmark_view.quote(sym)
            out[sym] = {
                "name": profiles.get(sym).get("name", sym),
                "last": q["last"],
                "change_pct": round((q["change_pct"] or 0) * 100, 2),
                "as_of": q["trade_date"],
                "points": len(benchmark_view._series(sym)),
            }
        except Exception:                                          # noqa: BLE001
            out[sym] = {"name": sym, "last": None}
    return out


@app.get("/api/demo/snapshot")
def snapshot():
    con = _ro()
    try:
        symbols = _symbols(con)
        news = _news(con)
        try:
            n_quotes = con.execute("SELECT COUNT(*) FROM quotes").fetchone()[0]
            n_news = con.execute("SELECT COUNT(*) FROM news_raw").fetchone()[0]
            n_impacts = con.execute("SELECT COUNT(*) FROM news_impact").fetchone()[0]
        except sqlite3.Error:
            n_quotes = n_news = n_impacts = 0
    finally:
        con.close()
    sched = _json_read(SCHEDULE_PATH)
    auto = _json_read(AUTO_PATH)
    return JSONResponse({
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "notice": NOTICE,
        "counts": {"quotes": n_quotes, "news": n_news, "impacts": n_impacts},
        "schedule": {
            "phase": sched.get("phase", "—"),
            "date": sched.get("date", ""),
            "last_premarket": sched.get("last_premarket"),
            "news_auto_enabled": bool(auto.get("enabled")),
        },
        "benchmarks": _benchmarks(),
        "symbols": symbols,
        "news": news,
    })


@app.get("/api/health")
def health():
    return {"ok": True, "mode": "read-only-demo"}
