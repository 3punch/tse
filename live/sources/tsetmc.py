"""Direct TSETMC CDN client — the reliable path for live quotes.

Why this module exists instead of just using `algotik_tse`:

    direct cdn.tsetmc.com      3/3 requests ok, 0.4 s average
    algotik market_watch       1/3 requests ok, 31 s average

Measured on 2026-10-24. The library routes through `old.tsetmc.com`, which is
slow and intermittently times out. The CDN host is a different service, answers
in under half a second, and is what this module talks to.

`algotik_tse` is still used — but only for data the CDN does not expose
(1-minute candles, order-book history, price adjustments) and never inside the
5-minute decision path.

Endpoint shapes verified live:
    GET /api/Instrument/GetInstrumentSearch/{name}        -> insCode lookup
    GET /api/ClosingPrice/GetClosingPriceInfo/{insCode}   -> full quote
    GET /api/ClosingPrice/GetClosingPriceDailyList/{ins}/{n} -> n daily bars
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any

CDN = "https://cdn.tsetmc.com/api"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "application/json",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

# Field mapping from the CDN payload to the column names panel_v2 already uses,
# so a live row can be appended to the research panel without translation.
QUOTE_MAP = {
    "priceFirst": "open",
    "priceMax": "high",
    "priceMin": "low",
    "pClosing": "close",
    "pDrCotVal": "last",
    "priceYesterday": "ref",
    "qTotTran5J": "volume",
    "qTotCap": "value",
    "zTotTran": "trade_count",
}


class TsetmcError(RuntimeError):
    pass


def _get(path: str, timeout: float = 12.0, retries: int = 4) -> Any:
    """GET with exponential backoff. Raises TsetmcError only after every attempt.

    The host degrades in bursts: measured 3/3 successes at 0.4 s, then 9/20 in a
    later cycle with the same code. A fixed short backoff is not enough, so the
    waits are 0.5, 1, 2, 4 s — long enough to ride out a burst, short enough that
    a genuinely dead host fails a cycle in ~8 s rather than minutes.
    """
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(f"{CDN}/{path}", headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:                                    # noqa: BLE001
            last = e
            if attempt < retries - 1:
                time.sleep(0.5 * (2 ** attempt))
    raise TsetmcError(f"{path}: {type(last).__name__}: {last}")


def resolve(symbol: str) -> dict:
    """Map a Persian symbol to its instrument record.

    The search endpoint returns partial matches, so an exact name comparison is
    required — searching 'فولاد' also returns 'فولاد مباركه اصفهان' and several
    funds. Preference order: exact lVal30 match, then exact lVal18AFC, then the
    first row whose name starts with the query.
    """
    q = urllib.parse.quote(symbol)
    data = _get(f"Instrument/GetInstrumentSearch/{q}")
    rows = data.get("instrumentSearch") or []
    if not rows:
        raise TsetmcError(f"symbol not found: {symbol}")

    def norm(s: str) -> str:
        return (s or "").replace("\u200c", "").strip()

    target = norm(symbol)
    for key in ("lVal30", "lVal18AFC"):
        for r in rows:
            if norm(r.get(key)) == target:
                return r
    for r in rows:
        if norm(r.get("lVal30")).startswith(target):
            return r
    return rows[0]


def quote(ins_code: str | int) -> dict:
    """One full quote row, mapped to panel column names, plus the raw payload."""
    data = _get(f"ClosingPrice/GetClosingPriceInfo/{ins_code}")
    d = data.get("closingPriceInfo") or {}
    if not d:
        raise TsetmcError(f"empty quote for insCode {ins_code}")

    row: dict[str, Any] = {"ins_code": str(ins_code)}
    for src, dst in QUOTE_MAP.items():
        row[dst] = d.get(src)

    # dEven/hEven are the trade date and last-trade time in Tehran, as integers
    # (20261024 / 123000). Kept raw so the caller decides how to parse them.
    row["d_even"] = d.get("dEven")
    row["h_even"] = d.get("hEven")
    state = d.get("instrumentState") or {}
    row["state"] = (state.get("cEtavalTitle") or "").strip()
    row["raw"] = d
    return row


def daily(ins_code: str | int, n: int = 30) -> list[dict]:
    """n most recent daily bars, newest first.

    Note on field names: in this payload `last` is a BOOLEAN flag, not a price.
    The last traded price is `pDrCotVal`. Mapping `last` -> price silently
    produced a column of True/False, so both are stored explicitly here.
    """
    data = _get(f"ClosingPrice/GetClosingPriceDailyList/{ins_code}/{n}")
    rows = data.get("closingPriceDaily") or []
    out = []
    for d in rows:
        out.append({
            "ins_code": str(ins_code),
            "d_even": d.get("dEven"),
            "open": d.get("priceFirst"),
            "high": d.get("priceMax"),
            "low": d.get("priceMin"),
            "close": d.get("pClosing"),        # official closing price
            "last_price": d.get("pDrCotVal"),  # last traded price
            "ref": d.get("priceYesterday"),
            "volume": d.get("qTotTran5J"),
            "value": d.get("qTotCap"),
            "trade_count": d.get("zTotTran"),
        })
    return out


def snapshot(symbols: list[str], pause: float = 0.15,
             ins_codes: dict[str, str] | None = None,
             workers: int = 8) -> list[dict]:
    """Quote every symbol once, concurrently. One failure does not abort the batch.

    Concurrency matters more than it looks. Measured latency per quote swings
    between 0.4 s and 7.5 s depending on network conditions, so a serial loop
    takes 8 s in a good window and 150 s in a bad one — the latter overruns a
    5-minute cadence once retries are added. With 8 workers the cycle costs
    roughly the slowest single request instead of their sum.

    `ins_codes` lets the caller skip the name->insCode lookup, which returns a
    16 KB search result per symbol and never changes once resolved.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    cache = dict(ins_codes or {})

    def one(s: str) -> dict:
        try:
            ins = cache.get(s)
            name = None
            if ins is None:
                inst = resolve(s)
                ins = str(inst["insCode"])
                name = inst.get("lVal30")
            row = quote(ins)
            row["symbol"] = s
            row["name"] = name
            return row
        except Exception as e:                                    # noqa: BLE001
            return {"symbol": s, "error": f"{type(e).__name__}: {e}"}

    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, s): s for s in symbols}
        for f in as_completed(futures):
            out.append(f.result())
    # Preserve the caller's ordering so output is deterministic.
    order = {s: i for i, s in enumerate(symbols)}
    out.sort(key=lambda r: order.get(r["symbol"], 10**6))
    return out


if __name__ == "__main__":
    # Smoke test: one snapshot of the 20-name universe.
    import sys

    sys.path.insert(0, ".")
    from live.config import UNIVERSE

    t0 = time.time()
    rows = snapshot(UNIVERSE)
    ok = [r for r in rows if "error" not in r]
    print(f"{len(ok)}/{len(rows)} quotes in {time.time() - t0:.1f}s\n")
    print(f"{'symbol':10s}{'insCode':>20s}{'last':>10s}{'close':>9s}{'vol':>14s}{'trades':>9s}")
    for r in rows:
        if "error" in r:
            print(f"{r['symbol']:10s}  ERROR {r['error'][:60]}")
            continue
        print(f"{r['symbol']:10s}{r['ins_code']:>20s}{(r['last'] or 0):>10,.0f}"
              f"{(r['close'] or 0):>9,.0f}{(r['volume'] or 0):>14,.0f}"
              f"{(r['trade_count'] or 0):>9,.0f}")
