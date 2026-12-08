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


def evaluate() -> dict:
    """Value the user's paper holdings with the latest local quote."""
    data = profile.load_profile()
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
        "notice": "پرتفوی کاغذی و فقط برای رصد است؛ هیچ سفارش واقعی ثبت نمیشود.",
    }


def check_alerts() -> dict:
    """Evaluate saved price alerts against the latest local quote."""
    data = profile.load_profile()
    rows = data.get("alerts") or []
    quotes = _quotes([r["symbol"] for r in rows])
    items = []
    for row in rows:
        last = _price(quotes.get(row["symbol"], {}))
        target = float(row["value"])
        triggered = (last is not None and (
            (row["kind"] == "above" and last >= target) or
            (row["kind"] == "below" and last <= target)))
        items.append({**row, "last": last, "triggered": triggered})
    return {
        "ok": True, "view": "alerts", "items": items,
        "triggered_count": sum(1 for x in items if x["triggered"]),
        "notice": "هشدارها فقط نمایشیاند و هیچ سفارشی ایجاد نمیکنند.",
    }
