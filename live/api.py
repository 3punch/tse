"""Local web app: paper-trading dashboard + background engine.

One command starts everything:

    python -m live.api            # then open http://127.0.0.1:8000

Three panels, which is exactly what was asked for:
  1. portfolio + every decision with its arithmetic
  2. symbols and prices
  3. news from the channels with sentiment

Every number on the page is read from SQLite. Nothing is hardcoded in the HTML —
the old reports/dashboard.html had its figures written into the markup, so it
went stale the moment the data changed.
"""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from live import broker, db, engine, scorer
from live.config import (HORIZON, POLL_SECONDS, QUANTILE, SLEEVE,
                         TRADING_ENABLED, UNIVERSE)

STATIC = Path(__file__).parent / "static"
_stop = threading.Event()
_worker: threading.Thread | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _worker
    db.init()
    _worker = threading.Thread(target=engine.loop, args=(_stop,), daemon=True)
    _worker.start()
    yield
    _stop.set()


app = FastAPI(title="TSE Paper Trading", lifespan=lifespan)


def _market_status() -> str:
    """Tehran session window, Sat–Wed. Approximate; the UI says so."""
    now = datetime.now()
    if now.weekday() in (3, 4):          # Thu, Fri — weekend
        return "closed"
    hm = now.hour * 60 + now.minute
    return "open" if 9 * 60 <= hm <= 12 * 60 + 30 else "closed"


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
            "ORDER BY id DESC LIMIT 40")]

        orders = [dict(r) for r in con.execute(
            "SELECT id, created_at, symbol, side, qty, ref_price, status, note "
            "FROM orders ORDER BY id DESC LIMIT 40")]

        events = [dict(r) for r in con.execute(
            "SELECT id, extracted_at, channel, posted_at, event_type, symbol,"
            " direction, confidence, substr(text,1,220) AS text FROM events "
            "ORDER BY id DESC LIMIT 60")]

        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("quotes", "bars_daily", "news_raw", "events",
                            "symbol_events", "decisions", "orders")}

    return {
        "meta": {
            "scorer": scorer.available(),
            "rule_hash": scorer.rule_hash(),
            "sleeve": SLEEVE,
            "horizon": HORIZON,
            "quantile": QUANTILE,
            "poll_seconds": POLL_SECONDS,
            "market": _market_status(),
            "trading_enabled": TRADING_ENABLED,
            "engine": engine.state(),
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": counts,
            "universe_size": len(UNIVERSE),
        },
        "portfolio": book,
        "prices": prices,
        "decisions": decisions,
        "orders": orders,
        "events": events,
    }


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def api_state():
    return JSONResponse(snapshot())


@app.post("/api/cycle")
def api_cycle():
    """Force one evaluation — handy for testing without waiting 5 minutes."""
    try:
        return {"ok": True, "result": engine.cycle(verbose=False)}
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json(snapshot())
            await websocket_hold()
    except WebSocketDisconnect:
        return


async def websocket_hold() -> None:
    import asyncio
    await asyncio.sleep(5)


def main() -> None:
    import uvicorn
    print("paper trading dashboard -> http://127.0.0.1:8000")
    print(f"engine cycle every {POLL_SECONDS}s, scorer={scorer.available()}")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    main()
