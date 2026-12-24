"""Paper portfolio and price alerts stored in the user profile.

No real orders, no brokerage connection, no writes to the paper-trading book.
Holdings are user-entered reference positions used only for display and
simple P/L arithmetic.
"""

from __future__ import annotations

from live import db, profile


def _quotes(symbols: list[str]) -> dict[str, dict]:
    if not symbols:
        return {}
    out: dict[str, dict] = {}
    with db.connect() as con:
        for sym in symbols:
            row = con.execute(
                "SELECT q.d_even, q.close, q.last, q.ref, q.volume, q.value"
                " FROM instruments i LEFT JOIN quotes q ON q.ins_code = i.ins_code"
                " WHERE i.symbol = ?"
                " ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1", (sym,)
            ).fetchone()
            if row:
                out[sym] = dict(row)
    return out


def _price(quote: dict) -> float | None:
    for key in ("last", "close"):
        value = quote.get(key)
        if value:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    return None


def evaluate(data: dict | None = None) -> dict:
    """Value a profile's paper holdings with the latest local quote.

    `data` is that user's profile; without it the single-user file is read.
    """
    data = profile.load_profile() if data is None else data
    rows = data.get("portfolio") or []
    quotes = _quotes([r["symbol"] for r in rows])
    items = []
    total_value = total_cost = 0.0
    for row in rows:
        q = quotes.get(row["symbol"], {})
        last = _price(q)
        shares, avg = float(row["shares"]), float(row["avg_cost"])
        cost = shares * avg
        value = shares * last if last else None
        prev = q.get("ref")
        day_pct = None
        if last and prev:
            try:
                day_pct = (last / float(prev) - 1) * 100
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        items.append({
            "symbol": row["symbol"], "shares": shares, "avg_cost": avg,
            "date": row.get("date", ""),
            "last": last, "value": value, "cost": cost,
            "pnl": (value - cost) if value is not None else None,
            "pnl_pct": ((value / cost - 1) * 100) if value is not None and cost else None,
            "day_pct": day_pct,
        })
        if value:
            total_value += value
            total_cost += cost
    for item in items:
        item["weight_pct"] = (item["value"] / total_value * 100
                              if item.get("value") and total_value else None)
    return {
        "ok": True, "view": "portfolio", "items": items,
        "total_value": total_value, "total_cost": total_cost,
        "pnl": (total_value - total_cost) if items else 0.0,
        "pnl_pct": ((total_value / total_cost - 1) * 100) if total_cost else None,
        "as_of": max((q.get("d_even") for q in quotes.values()), default=None),
        "notice": "پرتفوی کاغذی و فقط برای رصد است؛ هیچ سفارش واقعی ثبت نمی شود.",
    }


def check_alerts(data: dict | None = None) -> dict:
    """Evaluate saved price alerts against the latest local quote.

    The comparison itself now lives in `live.alerts`, which is also what the
    alert store, the cooldown logic and the richer rule kinds use. Before this,
    there were two crossing implementations — one here and one there — and two
    implementations of "is the price above the line" is exactly how two screens
    end up disagreeing about the same symbol.

    The response shape is unchanged on purpose: the profile, the endpoint and
    the existing tests all speak it, and `alerts.evaluate` also reports the
    cooldown-suppressed cases as plain rows rather than dropping them.
    """
    from live import alerts as alert_engine

    data = profile.load_profile() if data is None else data
    rows = data.get("alerts") or []
    quotes = _quotes([r["symbol"] for r in rows])

    # profile kinds are `above`/`below`; the engine calls them price_above and
    # price_below. Mapping beats duplicating the comparison.
    kinds = {"above": "price_above", "below": "price_below"}
    snapshots = {}
    for sym, quote in quotes.items():
        px = _price(quote)
        if px is not None:
            snapshots[sym] = {"symbol": sym, "last": px,
                              "integrity": "ok", "stale_days": None}

    rules = []
    for i, row in enumerate(rows):
        kind = kinds.get(str(row.get("kind")))
        if kind is None:
            continue
        try:
            value = float(row["value"])
        except (KeyError, TypeError, ValueError):
            continue
        rules.append(alert_engine.Rule(symbol=row["symbol"], kind=kind,
                                       value=value, id=f"profile-{i}"))
    fired = alert_engine.evaluate(rules, snapshots)
    by_id = {f"{a.symbol}|{a.kind}": a for a in fired}

    items = []
    for row in rows:
        last = _price(quotes.get(row["symbol"], {}))
        kind = kinds.get(str(row.get("kind")), "")
        hit = by_id.get(f"{row['symbol']}|{kind}")
        # An unknown price stays None, never False-as-in-not-crossed: "we do
        # not know" and "not crossed" are different answers.
        triggered = bool(hit) if last is not None else None
        items.append({**row, "last": last, "triggered": triggered})
    return {
        "ok": True, "view": "alerts", "items": items,
        "triggered_count": sum(1 for x in items if x["triggered"] is True),
        "unknown_count": sum(1 for x in items if x["triggered"] is None),
        "notice": "هشدارها فقط نمایشی اند و هیچ سفارشی ایجاد نمی کنند.",
    }
