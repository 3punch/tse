"""Read-only TSETMC market adapter.

The endpoint map and data-quality fixes here follow the public work in
github.com/msmahdinejad/iran-bourse-mcp, but this module stays local and
minimal: it writes nothing, changes no score, and never places an order.

Everything returned is *display-only market context*. Numbers marked
``estimated`` are derived, not reported facts.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from live.config import INS_CODES, UNIVERSE

BASE = "https://cdn.tsetmc.com/api"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
}
TIMEOUT = (3.05, 12)
CACHE_TTL_S = 60.0
MIN_INTERVAL_S = 0.5
MAX_LIMIT = 20

_NOTICE = (
    "اطلاعات بازار فقط برای رصد است؛ وارد رتبه بندی نمی شود و توصیهٔ خرید "
    "یا فروش نیست. برخی مقادیر تخمینی اند و با برچسب مشخص می شوند."
)
_empty = lambda what: f"{what} در حال حاضر در دسترس نیست."

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, object]] = {}
_last_call = [0.0]


def _f(value) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _i(value) -> int | None:
    n = _f(value)
    return None if n is None else int(round(n))


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _v(value):
    return value.get("value") if isinstance(value, dict) else value


def _clean(value) -> str:
    return str(value or "").replace("ي", "ی").replace("ك", "ک").strip()


def _date(value) -> str | None:
    text = str(value or "")
    if len(text) != 8 or not text.isdigit():
        return None
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _ins(symbol: str) -> str:
    code = INS_CODES.get(symbol)
    if not code:
        raise ValueError("symbol: not in the live universe")
    return str(code)


def _get(path: str, params: dict | None = None):
    key = (path, tuple(sorted((params or {}).items())))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
        wait = MIN_INTERVAL_S - (now - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    response = requests.get(BASE + path, params=params, headers=HEADERS,
                            timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    with _lock:
        _last_call[0] = time.monotonic()
        if len(_cache) > 80:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic(), payload)
    return payload


def _payload(response) -> object:
    """Unwrap TSETMC's case-inconsistent payload envelopes."""
    if not isinstance(response, dict):
        return []
    known = {"clienttype", "bestlimits", "marketwatch", "shareholders",
             "closingprice", "marketoverview", "closingpricedaily", "priceadjust",
             "indexb1", "indexb2", "msg", "instrumentstate"}
    for key, value in response.items():
        if key.lower() in known:
            return value
    return response.get("Data") or response.get("data") or []


# what a user is told when the upstream feed is unreachable; the technical
# detail stays in `detail` (and the server log) instead of on the page
_UPSTREAM_HINT = ("داده این بخش از سرور بیرونی نیامد (شبکه یا دسترسی محدود است). "
                  "کمی بعد دوباره تلاش کن.")


def _degraded(what: str, exc: Exception) -> dict:
    return {"ok": False, "view": what, "items": [], "notice": _NOTICE,
            "error": type(exc).__name__,
            "hint": _UPSTREAM_HINT,
            "detail": str(exc)[:300]}


def flow(symbol: str, days: int = 5) -> dict:
    """Recent real (حقیقی) vs legal (حقوقی) money flow."""
    try:
        days = max(1, min(20, int(days)))
        ins = _ins(symbol)
        rows = _payload(_get(f"/ClientType/GetClientTypeHistory/{ins}"))
        if isinstance(rows, dict):
            rows = [rows]
        ordered = sorted((r for r in rows if isinstance(r, dict)),
                         key=lambda r: r.get("recDate") or 0)[-days:]

        def side(row: dict, kind: str) -> dict:
            vol = _f(_v(row.get(f"{kind}_I_Volume"))) or 0
            cnt = _f(_v(row.get(f"buy_CountI" if kind == "buy" else "sell_CountI"))) or 0
            val = _f(_v(row.get(f"{kind}_I_Value")))
            return {"volume": int(vol), "count": int(cnt), "value": None if val is None else int(val),
                    "value_estimated": val is None,
                    "avg_per_participant": _r(val / cnt) if val is not None and cnt else None}

        items = []
        for r in reversed(ordered):
            buy, sell = side(r, "buy"), side(r, "sell")
            items.append({
                "date": _date(r.get("recDate")),
                "real_buy_volume": buy["volume"], "real_sell_volume": sell["volume"],
                "real_net_volume": buy["volume"] - sell["volume"],
                "real_net_value": (None if buy["value"] is None or sell["value"] is None
                                   else buy["value"] - sell["value"]),
                "real_net_value_estimated": bool(buy["value_estimated"] or sell["value_estimated"]),
                "real_buyer_power": _r((buy["avg_per_participant"] or 0) /
                                       (sell["avg_per_participant"] or 1)) if sell["avg_per_participant"] else None,
            })
        return {"ok": True, "view": "flow", "symbol": symbol, "items": items,
                "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("flow", exc)


def order_book(symbol: str) -> dict:
    """Five-level book with queue state, from the current session."""
    try:
        ins = _ins(symbol)
        info = _get(f"/Instrument/GetInstrumentInfo/{ins}")
        thr = (info.get("staticThreshold") or {}) if isinstance(info, dict) else {}
        upper, lower = _f(thr.get("psGelStaMax")), _f(thr.get("psGelStaMin"))
        rows = _payload(_get(f"/BestLimits/{ins}"))
        bids, asks = [], []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            level = _i(row.get("number")) or 0
            bv, av = _f(row.get("qTitMeDem")) or 0, _f(row.get("qTitMeOf")) or 0
            if bv > 0:
                bids.append({"level": level, "price": _f(row.get("pMeDem")),
                             "volume": int(bv), "orders": _i(row.get("zOrdMeDem")) or 0})
            if av > 0:
                asks.append({"level": level, "price": _f(row.get("pMeOf")),
                             "volume": int(av), "orders": _i(row.get("zOrdMeOf")) or 0})
        bids.sort(key=lambda x: x["level"])
        asks.sort(key=lambda x: x["level"])
        state, queue_volume = None, 0
        if bids and not asks and upper and bids[0]["price"] and bids[0]["price"] >= upper:
            state, queue_volume = "صف خرید", bids[0]["volume"]
        if asks and not bids and lower and asks[0]["price"] and asks[0]["price"] <= lower:
            state, queue_volume = "صف فروش", asks[0]["volume"]
        bid_volume = sum(b["volume"] for b in bids)
        ask_volume = sum(a["volume"] for a in asks)
        total = bid_volume + ask_volume
        return {
            "ok": True, "view": "order_book", "symbol": symbol,
            "bids": bids[:5], "asks": asks[:5], "queue": state,
            "queue_volume": queue_volume,
            "imbalance": _r((bid_volume - ask_volume) / total, 4) if total else None,
            "note": "سفارشهای خارج از محدودهٔ روز میتوانند مربوط به جلسهٔ بعد باشند.",
            "notice": _NOTICE, "error": "",
        }
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("order_book", exc)


def shareholders(symbol: str, limit: int = 5) -> dict:
    """Largest disclosed holders."""
    try:
        limit = max(1, min(10, int(limit)))
        rows = _payload(_get(f"/Shareholder/GetInstrumentShareHolderLast/{_ins(symbol)}"))
        holders = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            holders.append({
                "name": _clean(r.get("shareHolderName")),
                "shares": _i(r.get("numberOfShares")),
                "percent": _r(_f(r.get("perOfShares"))),
                "change": _i(r.get("changeAmount")),
            })
        holders.sort(key=lambda h: h["percent"] or 0, reverse=True)
        top = holders[:limit]
        return {"ok": True, "view": "shareholders", "symbol": symbol,
                "top5_percent": _r(sum(h["percent"] or 0 for h in top[:5])),
                "items": top, "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("shareholders", exc)


_MARKET_WATCH = ("/ClosingPrice/GetMarketWatch?market=0&industrialGroup="
                 "&showTraded=false&withBestLimits=true&hEven=0&RefID=0")


def _watch_rows() -> list[dict]:
    """Shape both the short-key live feed and the long-key variant."""
    rows = _payload(_get(_MARKET_WATCH))
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        trades = (_i(_v(r.get("ztt")) or r.get("zTotTran"))
                  or _i(r.get("tradeCount")) or 0)
        last = _f(_v(r.get("pdv")) or r.get("lastPrice"))
        yesterday = _f(r.get("py"))
        upper = _f(r.get("pMax") or r.get("maxValue"))
        lower = _f(r.get("pMin") or r.get("minValue"))
        volume = (_f(_v(r.get("qtj")) or r.get("tradeVolume"))
                  or _f(_v(r.get("ztt"))) or 0)
        value = (_f(_v(r.get("qtc")) or r.get("tradeValue"))
                 or _f(_v(r.get("ztd"))) or 0)
        limited = bool(upper and lower and upper != lower)
        out.append({
            "symbol": _clean(r.get("lva") or r.get("instrumentName")),
            "name": _clean(r.get("lvc") or r.get("companyNamePersian")),
            # `ztt` is the trade count; after the session the exchange keeps
            # `pdv`/`py` but resets it to zero. A real last price is still a
            # valid display value even when today's trade count is zero.
            "last": last,
            "change_pct": (_r((last - yesterday) / yesterday * 100)
                           if last and yesterday else
                           _f(_v(r.get("lastPriceChangePercent")))),
            "volume": int(volume), "value": int(value), "trades": trades,
            "at_upper_limit": bool(limited and last and upper and last >= upper),
            "at_lower_limit": bool(limited and last and lower and last <= lower),
            "effect_on_index": _f(r.get("effectonIndex")),
            "vwap": _r(value / volume) if volume else None,
        })
    return out


def _tracked(rows: list[dict]) -> list[dict]:
    """Only the symbols this project actually analyses — no funds, options or gold."""
    return [r for r in rows if r.get("symbol") in UNIVERSE]


def market_status() -> dict:
    try:
        rows = _tracked(_watch_rows())
        now = datetime.now(ZoneInfo("Asia/Tehran"))
        return {"ok": True, "view": "market_status",
                "local_time": now.isoformat(timespec="minutes"),
                "traded_symbols": len([r for r in rows if r["volume"] > 0]),
                "gainers": len([r for r in rows if (r["change_pct"] or 0) > 0]),
                "losers": len([r for r in rows if (r["change_pct"] or 0) < 0]),
                "at_upper_limit": len([r for r in rows if r["at_upper_limit"]]),
                "at_lower_limit": len([r for r in rows if r["at_lower_limit"]]),
                "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("market_status", exc)


_PRESETS = {
    "gainers": lambda r: (r["change_pct"] or 0),
    "losers": lambda r: -(r["change_pct"] or 0),
    "value": lambda r: r["value"],
    "buy_queue": lambda r: (1 if r["at_upper_limit"] else 0, r["value"]),
    "index_effect": lambda r: r["effect_on_index"] or 0,
}


PRESETS = _PRESETS      # public allowlist for the HTTP layer


def screener(preset: str = "gainers", limit: int = 10) -> dict:
    """A few safe, transparent market filters. Not a signal or a recommendation."""
    try:
        if preset not in _PRESETS:
            raise ValueError("preset: invalid")
        limit = max(1, min(MAX_LIMIT, int(limit)))
        rows = _tracked(_watch_rows())
        rows = [r for r in rows if r["volume"] > 0]
        if preset == "buy_queue":
            rows = [r for r in rows if r["at_upper_limit"]]
        rows.sort(key=_PRESETS[preset], reverse=True)
        return {"ok": True, "view": "screener", "preset": preset,
                "items": rows[:limit], "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("screener", exc)


def heatmap() -> dict:
    """Market map: size = share of index effect, colour = daily change.

    TSETMC's `effectonIndex` is a signed point contribution, not a weight.
    For sizing we use its absolute value so a large negative contributor is
    still a large tile. The displayed `weight_pct` is the share of total
    absolute index effect within the 33-name tracked universe.
    """
    try:
        rows = _tracked(_watch_rows())
        use_effect = any(abs(r.get("effect_on_index") or 0) > 0 for r in rows)
        basis = "effect_on_index" if use_effect else "value"
        total = sum(abs(r.get(basis) or 0) for r in rows)
        items = []
        for r in rows:
            eff = r.get("effect_on_index") or 0
            size = abs(r.get(basis) or 0)
            items.append({
                "symbol": r["symbol"],
                "name": r.get("name") or "",
                "last": r.get("last"),
                "change_pct": r.get("change_pct"),
                "effect_on_index": _r(eff),
                "weight_basis": basis,
                "weight_pct": _r(size / total * 100) if total else 0.0,
                "value": r.get("value") or 0,
                "trades": r.get("trades") or 0,
            })
        items.sort(key=lambda x: (x["weight_pct"], abs(x["change_pct"] or 0)), reverse=True)
        return {"ok": True, "view": "heatmap", "items": items,
                "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("heatmap", exc)


def watchlist_flow(symbols: list[str] | None = None) -> dict:
    """Real-net flow for the symbols the user follows (display-only)."""
    try:
        symbols = [s for s in (symbols or UNIVERSE) if s in UNIVERSE][:MAX_LIMIT]
        payload = _payload(_get("/ClientType/GetClientTypeAll"))
        by_code = {}
        for r in payload if isinstance(payload, list) else []:
            if isinstance(r, dict):
                by_code[str(r.get("insCode") or "")] = r
        items = []
        for sym in symbols:
            row = by_code.get(str(INS_CODES.get(sym)))
            if not row:
                continue
            buy = _f(_v(row.get("buy_I_Volume"))) or 0
            sell = _f(_v(row.get("sell_I_Volume"))) or 0
            items.append({"symbol": sym, "real_net_volume": int(buy - sell),
                          "value_estimated": True})
        items.sort(key=lambda x: x["real_net_volume"], reverse=True)
        return {"ok": True, "view": "watchlist_flow", "items": items,
                "notice": _NOTICE + " جریان ریالی تخمینی است.", "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("watchlist_flow", exc)


def _price_series(symbol: str, limit: int = 160) -> list[dict]:
    rows = _payload(_get(f"/ClosingPrice/GetClosingPriceDailyList/{_ins(symbol)}/0"))
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        day, close = _i(r.get("dEven")), _f(r.get("pClosing"))
        if not day or close is None or close <= 0:
            continue
        out.append({"date": day, "close": close, "volume": _i(r.get("qTotTran5J")) or 0})
    out.sort(key=lambda x: x["date"])
    return out[-limit:]


def _ema(values: list[float], period: int) -> list[float | None]:
    if not values:
        return []
    alpha = 2 / (period + 1)
    out: list[float | None] = [None] * (len(values) - 1)
    seed = sum(values[:period]) / period
    out.append(seed)
    for value in values[period:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def _rsi(values: list[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out
    gains = [max(0.0, values[i] - values[i - 1]) for i in range(1, len(values))]
    losses = [max(0.0, values[i - 1] - values[i]) for i in range(1, len(values))]
    avg_gain, avg_loss = sum(gains[:period]) / period, sum(losses[:period]) / period
    out[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, len(values)):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def indicators(symbol: str, days: int = 90) -> dict:
    """Simple moving averages, RSI, MACD and Bollinger bands, computed locally."""
    try:
        days = max(30, min(180, int(days)))
        series = _price_series(symbol, limit=days + 30)
        closes = [x["close"] for x in series]
        if len(closes) < 20:
            raise ValueError("not enough price history")
        sma20, ema12, ema26 = [], _ema(closes, 12), _ema(closes, 26)
        rsi14 = _rsi(closes, 14)
        macd = [(a - b) if a is not None and b is not None else None
                for a, b in zip(ema12, ema26)]
        for i in range(len(closes)):
            window = closes[max(0, i - 19):i + 1]
            sma20.append(sum(window) / len(window))
        bb_upper, bb_lower = [], []
        for i in range(len(closes)):
            window = closes[max(0, i - 19):i + 1]
            mean = sum(window) / len(window)
            sd = (sum((v - mean) ** 2 for v in window) / len(window)) ** 0.5
            bb_upper.append(mean + 2 * sd)
            bb_lower.append(mean - 2 * sd)
        items = []
        start = max(0, len(series) - days)
        for j, row in enumerate(series[start:], start=start):
            items.append({
                "date": _date(row["date"]), "close": row["close"],
                "sma20": _r(sma20[j]), "rsi14": _r(rsi14[j]),
                "macd": _r(macd[j]), "bb_upper": _r(bb_upper[j]),
                "bb_lower": _r(bb_lower[j]),
            })
        last = items[-1]
        return {"ok": True, "view": "indicators", "symbol": symbol,
                "items": items,
                "summary": {"close": last["close"], "sma20": last["sma20"],
                            "rsi14": last["rsi14"], "macd": last["macd"]},
                "notice": ("اندیکاتور ها از قیمتهای روزانه محاسبه می شوند؛ "
                           "سیگنال خرید یا فروش نیستند."), "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("indicators", exc)


def index_history(days: int = 120) -> dict:
    """Recent daily history of the main Tehran index."""
    try:
        days = max(20, min(500, int(days)))
        indices = _payload(_get("/Index/GetIndexB1LastAll/All/1"))
        candidates = [r for r in indices if isinstance(r, dict)] if isinstance(indices, list) else []
        headline = next((r for r in candidates
                         if "شاخص کل بورس" in _clean(r.get("lVal30"))), None)
        if headline is None:
            headline = next((r for r in candidates
                             if "شاخص کل" in _clean(r.get("lVal30"))), None)
        if headline is None:
            headline = next((r for r in candidates
                             if _clean(r.get("lVal30")).startswith("شاخص")), None)
        if headline is None:
            raise ValueError("main index not found")
        ins = str(headline.get("insCode") or "")
        rows = _payload(_get(f"/Index/GetIndexB2History/{ins}"))
        items = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            day, close = _i(r.get("dEven")), _f(r.get("xNivInuClMresIbs"))
            if day and close and close > 0:
                items.append({"date": _date(day), "close": close,
                              "low": _f(r.get("xNivInuPbMresIbs")),
                              "high": _f(r.get("xNivInuPhMresIbs"))})
        items.sort(key=lambda x: x["date"] or "")
        items = items[-days:]
        return {"ok": True, "view": "index_history", "name": _clean(headline.get("lVal30")),
                "items": items, "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("index_history", exc)


def supervisor(symbol: str, limit: int = 5) -> dict:
    """Recent exchange notices and trading-state history for one symbol."""
    try:
        limit = max(1, min(10, int(limit)))
        ins = _ins(symbol)
        messages = _payload(_get(f"/Msg/GetMsgByInsCode/{ins}"))
        notes = []
        for r in messages if isinstance(messages, list) else []:
            if not isinstance(r, dict):
                continue
            notes.append({"date": _date(r.get("dEven")),
                          "title": _clean(r.get("tseTitle")),
                          "text": _clean(r.get("tseDesc"))[:240]})
        notes.sort(key=lambda x: x["date"] or "", reverse=True)
        states = _payload(_get(f"/MarketData/GetInstrumentStateAll/{ins}"))
        changes = []
        for r in states if isinstance(states, list) else []:
            if not isinstance(r, dict):
                continue
            changes.append({"date": _date(r.get("dEven")),
                            "state": _clean(r.get("cEtavalTitle")),
                            "code": _clean(r.get("cEtaval"))})
        changes.sort(key=lambda x: x["date"] or "", reverse=True)
        return {"ok": True, "view": "supervisor", "symbol": symbol,
                "messages": notes[:limit], "states": changes[:limit],
                "notice": _NOTICE, "error": ""}
    except Exception as exc:                                      # noqa: BLE001
        return _degraded("supervisor", exc)
