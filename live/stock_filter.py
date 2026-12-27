"""Explicit, read-only filter over stored quotes and local bar history.

Answers everyday questions such as «فلزات اساسی با رشد بالای ۵٪ و قیمت زیر
۲۰۰۰ ریال» without inventing a composite score or a recommendation. Every row
shows the exact numbers that made it pass, and rows dropped for missing data are
counted instead of silently treated as zero.

Sources already present in the product (no new data collection):
  * `configs/symbol_profiles.json` — official TSETMC sector and company name
  * `quotes` / `broker.tradability` — last price, daily move, value, halt state
  * `api_features._build_rows("1d")` — 5- and 20-session returns from local bars
"""

from __future__ import annotations

import math
from typing import Any

from live import broker, db, profiles
from live.config import UNIVERSE

WINDOWS = {
    "1d": ("تغییر امروز", "change_pct"),
    "5d": ("رشد ۵ جلسه", "ret_5"),
    "20d": ("رشد ۲۰ جلسه", "ret_20"),
}
DIRECTIONS = {"above": "بیشتر از", "below": "کمتر از"}
SORTS = ("symbol", "sector", "price", "change_pct", "ret_5", "ret_20", "value")
NOTICE = (
    "فقط فیلتر و نمایش دادهٔ ثبت‌شده است؛ نه رتبه‌بندی، نه امتیاز ترکیبی و "
    "نه توصیهٔ خرید یا فروش."
)


def sector_list() -> list[str]:
    """Distinct sectors of the configured universe, sorted for the UI select."""
    syms = (profiles.load().get("symbols") or {})
    found = {
        str(syms.get(sym, {}).get("sector") or "").strip()
        for sym in UNIVERSE
    }
    return sorted(s for s in found if s)


def _rate(row: dict[str, Any], key: str) -> float | None:
    """Stored move in percent (None stays None, never silently zero)."""
    v = row.get(key)
    if v is None:
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(n) else round(n * 100.0, 2)


def _amount(row: dict[str, Any], key: str) -> float | None:
    v = row.get(key)
    if v is None:
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(n) else round(n, 2)


def _date_str(d_even) -> str | None:
    if d_even is None:
        return None
    s = str(int(d_even))
    if len(s) != 8:
        return None
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _parse_watchlist(raw: str | None) -> set[str] | None:
    if raw is None or not str(raw).strip():
        return None
    parts = str(raw).replace("،", ",").split(",")
    return {p.strip() for p in parts if p.strip()}


def parse_controls(
    *,
    sector: str | None = None,
    window: str | None = None,
    direction: str | None = None,
    growth_pct: float | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    watchlist: str | None = None,
    exclude_halted: bool = False,
    sort: str | None = None,
    descending: bool = True,
) -> dict[str, Any]:
    """Validate the explicit filter choices; never guess an invalid value."""
    window = window or "1d"
    if window not in WINDOWS:
        raise ValueError("window: must be one of " + ", ".join(WINDOWS))
    direction = direction or "above"
    if direction not in DIRECTIONS:
        raise ValueError("direction: must be above or below")
    sector = (str(sector).strip() if sector is not None else "") or None
    if sector is not None and sector not in sector_list():
        raise ValueError("sector: unknown sector")
    sort = sort or WINDOWS[window][1]
    if sort not in SORTS:
        raise ValueError("sort: must be one of " + ", ".join(SORTS))

    def _float(raw, name: str, lo: float, hi: float) -> float | None:
        if raw is None or str(raw).strip() == "":
            return None
        try:
            v = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{name}: must be a number") from None
        if not math.isfinite(v) or v < lo or v > hi:
            raise ValueError(f"{name}: out of range")
        return v

    growth_pct = _float(growth_pct, "growth_pct", -100.0, 1000.0)
    price_min = _float(price_min, "price_min", 0.0, 1e12)
    price_max = _float(price_max, "price_max", 0.0, 1e12)
    if price_min is not None and price_max is not None and price_min > price_max:
        raise ValueError("price_min: must not exceed price_max")
    return {
        "sector": sector,
        "window": window,
        "direction": direction,
        "growth_pct": growth_pct,
        "price_min": price_min,
        "price_max": price_max,
        "watchlist": _parse_watchlist(watchlist),
        "exclude_halted": bool(exclude_halted),
        "sort": sort,
        "descending": bool(descending),
    }


def build_candidates(
    quotes: list[dict[str, Any]],
    history: list[dict[str, Any]] | None = None,
    *,
    profiles_map: dict[str, dict] | None = None,
    tradability: dict[str, str] | None = None,
    latest_session: int | None = None,
) -> list[dict[str, Any]]:
    """Join current quotes with local-history returns into filterable rows."""
    profs = profiles_map if profiles_map is not None else (profiles.load().get("symbols") or {})
    hist = {str(r.get("symbol")): r for r in (history or [])}
    trad = tradability or {}
    latest = latest_session or max(
        (int(r["d_even"]) for r in quotes if r.get("d_even")), default=None
    )
    out: list[dict[str, Any]] = []
    for q in quotes:
        sym = str(q["symbol"])
        p = profs.get(sym) or {}
        h = hist.get(sym) or {}
        last = _amount(q, "last") if q.get("last") is not None else _amount(q, "close")
        ref = _amount(q, "ref")
        change_pct = round((last / ref - 1.0) * 100.0, 2) if last and ref else None
        d_even = int(q["d_even"]) if q.get("d_even") else None
        out.append({
            "symbol": sym,
            "name": str(p.get("name") or q.get("name") or sym),
            "sector": str(p.get("sector") or "").strip() or None,
            "price": last,
            "change_pct": change_pct,
            "ret_5": _rate(h, "ret_5"),
            "ret_20": _rate(h, "ret_20"),
            "value": _amount(q, "value"),
            "d_even": d_even,
            "as_of": _date_str(d_even),
            "halted": bool(trad.get(sym) and trad[sym] != broker.TRADABILITY_ALLOWED),
            "data_stale": bool(latest and d_even and d_even < latest),
        })
    return out


def apply_filters(
    candidates: list[dict[str, Any]],
    controls: dict[str, Any],
) -> dict[str, Any]:
    """Filter, count data exclusions, and sort — without any composite score."""
    window_key = WINDOWS[controls["window"]][1]
    want_growth = controls["growth_pct"] is not None
    excluded = {"no_quote": 0, "excluded_halted": 0, "excluded_no_growth": 0}
    kept = []
    for row in candidates:
        if row.get("price") is None:
            excluded["no_quote"] += 1
            continue
        if controls["exclude_halted"] and row.get("halted"):
            excluded["excluded_halted"] += 1
            continue
        growth = row.get(window_key)
        if want_growth and growth is None:
            excluded["excluded_no_growth"] += 1
            continue
        if controls["sector"] and row.get("sector") != controls["sector"]:
            continue
        if controls["watchlist"] is not None and row["symbol"] not in controls["watchlist"]:
            continue
        if controls["price_min"] is not None and row["price"] < controls["price_min"]:
            continue
        if controls["price_max"] is not None and row["price"] > controls["price_max"]:
            continue
        if want_growth:
            if controls["direction"] == "above" and growth < controls["growth_pct"]:
                continue
            if controls["direction"] == "below" and growth > controls["growth_pct"]:
                continue
        kept.append(row)

    sort = controls["sort"]
    descending = controls["descending"]
    if sort == "symbol":
        kept.sort(key=lambda r: r["symbol"], reverse=descending)
    else:
        kept.sort(key=lambda r: (r.get(sort) is None,
                                 -(r.get(sort) or 0.0) if descending
                                 else (r.get(sort) or 0.0)))
    return {
        "items": kept,
        "counts": {
            "universe": len(candidates),
            "matched": len(kept),
            **excluded,
        },
    }


def history_returns(symbols: list[str] | None = None) -> tuple[dict[str, dict], list[str]]:
    """5- and 20-session returns from the cached daily bars (no full screener)."""
    from live import features

    syms = list(symbols or UNIVERSE)
    try:
        frames = features._daily_history(syms)
    except Exception as exc:                                      # noqa: BLE001
        return {}, [f"history: {type(exc).__name__}"]
    out: dict[str, dict] = {}
    for sym, df in frames.items():
        if df is None or getattr(df, "empty", True) or "close" not in df:
            continue
        closes = df["close"].dropna()
        ret_5 = (float(closes.iloc[-1] / closes.iloc[-6] - 1)
                 if len(closes) >= 6 and closes.iloc[-6] else None)
        ret_20 = (float(closes.iloc[-1] / closes.iloc[-21] - 1)
                  if len(closes) >= 21 and closes.iloc[-21] else None)
        out[str(sym)] = {"symbol": str(sym), "ret_5": ret_5, "ret_20": ret_20}
    return out, []


def current_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    """Read the live DB and cached local-history rows (no writes, no network)."""
    marks = ",".join("?" for _ in UNIVERSE)
    with db.connect() as con:
        rows = con.execute(
            "SELECT i.symbol, i.name, q.last, q.close, q.ref, q.d_even, q.value"
            " FROM instruments i"
            " LEFT JOIN quotes q ON q.ins_code = i.ins_code AND q.id ="
            "   (SELECT id FROM quotes WHERE ins_code = i.ins_code"
            "    ORDER BY d_even DESC, h_even DESC LIMIT 1)"
            f" WHERE i.symbol IN ({marks}) ORDER BY i.symbol", tuple(UNIVERSE)
        ).fetchall()
        quotes = [dict(r) for r in rows]
        trad = {sym: broker.tradability(con, sym)[0] for sym in UNIVERSE}
    hist_map, failures = history_returns()
    history = list(hist_map.values())
    return build_candidates(quotes, history, tradability=trad), failures
