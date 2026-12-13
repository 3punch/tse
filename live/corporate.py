"""Structured corporate actions from TSETMC, stored outside the trading book.

TSETMC's ``GetPriceAdjustList`` does not always declare the action type, so we
record what it actually publishes: adjusted close, unadjusted close, the
derived ratio, and the raw row. Nothing here changes scores or places orders.
"""

from __future__ import annotations

import json
from datetime import date, datetime

from live import bourse, db
from live.config import INS_CODES, UNIVERSE

_NOTICE = (
    "تعدیلها فقط برای بررسی کیفیت دادهاند؛ نوع رویداد همیشه مشخص نیست و "
    "هیچ اثر بر رتبه بندی یا معامله ندارند."
)


def _ratio(row: dict) -> float | None:
    adjusted = row.get("pClosing")
    unadjusted = row.get("pClosingNotAdjusted")
    try:
        adjusted, unadjusted = float(adjusted), float(unadjusted)
    except (TypeError, ValueError):
        return None
    if not adjusted or not unadjusted:
        return None
    return round(adjusted / unadjusted, 10)


def fetch(symbol: str) -> list[dict]:
    """Read the raw price-adjust list for one tracked symbol."""
    if symbol not in UNIVERSE:
        raise ValueError("symbol: not in the live universe")
    ins = str(INS_CODES[symbol])
    payload = bourse._get(f"/ClosingPrice/GetPriceAdjustList/{ins}")
    rows = bourse._payload(payload)
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("dEven"):
            continue
        ratio = _ratio(row)
        out.append({
            "ins_code": ins, "symbol": symbol,
            "d_even": int(row["dEven"]), "kind": "price_adjust",
            "ratio": ratio,
            "close_adjusted": row.get("pClosing"),
            "close_unadjusted": row.get("pClosingNotAdjusted"),
            "corporate_type_code": row.get("corporateTypeCode"),
            "raw_json": json.dumps(row, ensure_ascii=False, sort_keys=True),
        })
    return out


def sync(symbols: list[str] | None = None) -> dict:
    """Fetch and insert missing actions. Idempotent; never touches orders."""
    wanted = symbols or list(UNIVERSE)
    fetched = inserted = 0
    failed = []
    con = db.connect()
    try:
        for symbol in wanted:
            try:
                rows = fetch(symbol)
                fetched += len(rows)
                for row in rows:
                    cur = con.execute(
                        "INSERT OR IGNORE INTO corporate_actions"
                        " (ins_code,symbol,d_even,kind,ratio,close_adjusted,"
                        " close_unadjusted,corporate_type_code,raw_json,fetched_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (row["ins_code"], row["symbol"], row["d_even"], row["kind"],
                         row["ratio"], row["close_adjusted"], row["close_unadjusted"],
                         row["corporate_type_code"], row["raw_json"],
                         datetime.now().isoformat(timespec="seconds")))
                    inserted += cur.rowcount
            except Exception as exc:                          # noqa: BLE001
                failed.append(f"{symbol}: {type(exc).__name__}")
        con.commit()
    finally:
        con.close()
    return {"ok": not failed, "view": "corporate_sync", "fetched": fetched,
            "inserted": inserted, "failed": failed, "notice": _NOTICE}


def load(symbol: str | None = None, limit: int = 500) -> dict:
    con = db.connect()
    try:
        if symbol:
            rows = con.execute(
                "SELECT symbol,d_even,kind,ratio,close_adjusted,close_unadjusted,"
                " corporate_type_code FROM corporate_actions"
                " WHERE symbol=? ORDER BY d_even DESC LIMIT ?",
                (symbol, limit)).fetchall()
        else:
            rows = con.execute(
                "SELECT symbol,d_even,kind,ratio,close_adjusted,close_unadjusted,"
                " corporate_type_code FROM corporate_actions"
                " ORDER BY d_even DESC, symbol LIMIT ?", (limit,)).fetchall()
    finally:
        con.close()
    items = [dict(r) for r in rows]
    return {"ok": True, "view": "corporate_actions", "items": items,
            "notice": _NOTICE}


def ratio_for(symbol: str, d_even: int) -> float | None:
    con = db.connect()
    try:
        row = con.execute(
            "SELECT ratio FROM corporate_actions"
            " WHERE symbol=? AND d_even=? ORDER BY id DESC LIMIT 1",
            (symbol, d_even)).fetchone()
    finally:
        con.close()
    return float(row["ratio"]) if row and row["ratio"] is not None else None


def ratio_near(symbol: str, d_even: int, window_days: int = 45) -> float | None:
    """Nearest published adjustment ratio around an event date, if any."""
    try:
        target = datetime.strptime(str(d_even), "%Y%m%d").date()
    except (TypeError, ValueError):
        return None
    best = None
    for row in load(symbol=symbol, limit=200)["items"]:
        try:
            when = datetime.strptime(str(row["d_even"]), "%Y%m%d").date()
        except (TypeError, ValueError):
            continue
        gap = abs((when - target).days)
        if gap <= window_days and (best is None or gap < best[0]):
            best = (gap, row.get("ratio"))
    return best[1] if best and best[1] is not None else None


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Sync TSETMC price adjustments")
    parser.add_argument("--symbols", default="", help="comma-separated symbols")
    args = parser.parse_args()
    wanted = [s.strip() for s in args.symbols.replace("،", ",").split(",") if s.strip()] or None
    print(json.dumps(sync(wanted), ensure_ascii=False, indent=2))
