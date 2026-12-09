"""Paper broker: cash, positions, fills, costs. No real orders exist anywhere.

Hard constraints baked in, each traceable to a research finding:

1. **Costs are charged.** 1.25% round trip (docs/KEY_NUMBERS.md), split 0.625%
   per side. A paper engine that ignores costs reports a strategy the research
   already proved is unprofitable after costs.

2. **A halted symbol cannot fill.** The research found 13.3% of bars sit at a
   price limit and that halt gaps produced phantom entries. So before any fill
   the broker consults `symbol_events`: if the latest supervisor event for that
   symbol is a halt with no later resume, the order is recorded as
   NO_FILL_HALTED and no position is opened.

3. **Every order is recorded even when it does not fill.** Silent rejection is
   how a backtest lies.

There is no broker credential in this project and no code path that could send a
real order. That is intentional and should stay true.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from live.config import COST_RT_MAIN

TRADABILITY_ALLOWED = "ALLOWED"
TRADABILITY_HALTED = "HALTED"
TRADABILITY_UNKNOWN = "UNKNOWN"
_ALLOWED_STATE = "مجاز"
_HALT_MARKERS = ("ممنوع", "توقف")
_RESUME_MARKER = "بازگشایی"

START_CASH = 1_000_000_000        # 1 billion rial, arbitrary but fixed
COST_SIDE = COST_RT_MAIN / 2      # 0.625% per side


def _event_date(value) -> object | None:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def tradability(con: sqlite3.Connection, symbol: str, *, at=None,
                expected_session: int | None = None) -> tuple[str, str]:
    """Single tradability decision from the latest current-session quote.

    The live exchange ``quotes.state`` is primary. ``symbol_events`` is a
    secondary veto only when a halt/resume event is newer than the quote date.
    Missing, stale or unrecognised state is UNKNOWN and never silently allowed.
    """
    from live import scorer

    if expected_session is None:
        expected_session = scorer.price_freshness(con, at=at)["expected_session"]
    session = int(expected_session)

    row = con.execute(
        "SELECT q.state, COALESCE(q.last, q.close) px, q.d_even, q.h_even, "
        "COALESCE(q.volume,0), COALESCE(q.trade_count,0), "
        "COALESCE(q.open,0), COALESCE(q.high,0), COALESCE(q.low,0), "
        "COALESCE(q.ref,0), COALESCE(q.close,0), COALESCE(q.last,0) "
        "FROM quotes q JOIN instruments i USING(ins_code) "
        "WHERE i.symbol = ? AND q.d_even = ? "
        "ORDER BY q.h_even DESC, q.id DESC LIMIT 1", (symbol, session)).fetchone()
    if row is None:
        return TRADABILITY_UNKNOWN, "no current-session quote"
    state = str(row[0] or "").strip()
    px = row[1]
    if px is None or float(px) <= 0:
        return TRADABILITY_UNKNOWN, "no usable current price"
    if any(marker in state for marker in _HALT_MARKERS):
        return TRADABILITY_HALTED, f"quote state: {state}"
    if state != _ALLOWED_STATE:
        return TRADABILITY_UNKNOWN, f"unknown quote state: {state or 'empty'}"
    # A quote can carry a positive price while having no trading at all
    # (observed on a watch symbol: close=last=ref=2125, volume=0,
    # trade_count=0, all OHLC zero). Treating that placeholder as ALLOWED
    # advertised a tradable symbol with no executable market. UNKNOWN is
    # conservative and never silently permits an entry.
    volume, trades = float(row[4]), float(row[5])
    o, h, l = float(row[6]), float(row[7]), float(row[8])
    ref, close, last = float(row[9]), float(row[10]), float(row[11])
    if (volume <= 0 and trades <= 0 and o <= 0 and h <= 0 and l <= 0
            and close > 0 and abs(close - last) < 1e-9
            and abs(close - ref) < 1e-9):
        return TRADABILITY_UNKNOWN, "placeholder quote: no trading activity"

    event = con.execute(
        "SELECT gregorian, title FROM symbol_events "
        "WHERE symbol = ? AND (title LIKE '%توقف%' OR title LIKE '%بازگشایی%') "
        "ORDER BY gregorian DESC, event_id DESC LIMIT 1", (symbol,)).fetchone()
    if event is not None:
        event_day = _event_date(event[0])
        title = str(event[1] or "")
        if event_day is None:
            return TRADABILITY_UNKNOWN, "ambiguous supervisor event date"
        quote_day = datetime.strptime(str(session), "%Y%m%d").date()
        # Only a halt/resume on the expected session may override the quote;
        # a later event is in the future relative to this evaluation.
        if event_day == quote_day:
            if any(marker in title for marker in _HALT_MARKERS):
                return TRADABILITY_HALTED, f"halt event: {title[:60]}"
            if _RESUME_MARKER in title:
                return TRADABILITY_ALLOWED, "quote state مجاز; resumed"

    return TRADABILITY_ALLOWED, "quote state مجاز"


def _halted(con: sqlite3.Connection, symbol: str, *, at=None,
            expected_session: int | None = None) -> tuple[bool, str]:
    """Backward-compatible boolean wrapper over centralized tradability.

    UNKNOWN is treated as not tradable for all existing boolean consumers.
    Callers that need to distinguish a clear halt from missing evidence should
    call :func:`tradability` directly.
    """
    state, why = tradability(con, symbol, at=at,
                             expected_session=expected_session)
    return state != TRADABILITY_ALLOWED, why


def _cash(con: sqlite3.Connection) -> float:
    row = con.execute(
        "SELECT cash FROM account WHERE id = 1").fetchone()
    if row is None:
        con.execute("INSERT INTO account (id, cash, start_cash) VALUES (1,?,?)",
                    (START_CASH, START_CASH))
        return START_CASH
    return float(row["cash"])


def _side(cost_rt: float | None) -> float:
    """Per-side fee fraction. None keeps the historical 1.25% round trip.

    `cost_rt` is optional everywhere so existing callers (api.py, scripts, old
    tests) keep the exact old behaviour. Only the decision engine passes the
    user's saved cost scenario.
    """
    return (COST_RT_MAIN if cost_rt is None else cost_rt) / 2


def equity(con: sqlite3.Connection, cost_rt: float | None = None) -> dict:
    """Cash plus open positions marked at the latest quote."""
    side = _side(cost_rt)
    cash = _cash(con)
    pos = con.execute(
        "SELECT p.symbol, p.qty, p.entry_price, p.entry_cost, "
        "  (SELECT q.last FROM quotes q JOIN instruments i USING(ins_code) "
        "   WHERE i.symbol = p.symbol ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1) px "
        "FROM positions p WHERE p.closed_at IS NULL").fetchall()
    holdings, mkt = [], 0.0
    for r in pos:
        px = r["px"] or r["entry_price"]
        val = px * r["qty"]
        mkt += val
        # Prefer the fee actually charged at entry. Older rows may have a NULL
        # entry_cost, in which case reconstruct it from the current side rate.
        entry_cost = r["entry_cost"]
        cost_basis = (r["entry_price"] * r["qty"] +
                      (entry_cost if entry_cost is not None
                       else r["entry_price"] * r["qty"] * side))
        holdings.append({
            "symbol": r["symbol"], "qty": r["qty"],
            "entry": r["entry_price"], "last": px,
            "value": val,
            "pnl": val - cost_basis,
            "pnl_pct": (val / cost_basis - 1) if cost_basis else 0.0,
        })
    total = cash + mkt
    start = float(con.execute("SELECT start_cash FROM account WHERE id=1").fetchone()[0])
    return {
        "cash": cash, "market_value": mkt, "equity": total,
        "start_cash": start,
        "total_return": total / start - 1 if start else 0.0,
        "positions": holdings,
    }


def buy(con: sqlite3.Connection, symbol: str, price: float, sleeve: float,
        decision_id: int | None, note: str = "",
        cost_rt: float | None = None) -> dict:
    """Open a position sized at `sleeve` of equity. Returns the order record."""
    side = _side(cost_rt)
    eq = equity(con, cost_rt=cost_rt)["equity"]
    budget = eq * sleeve
    qty = int(budget // price) if price > 0 else 0
    if qty <= 0:
        return _order(con, decision_id, symbol, "BUY", 0, price,
                      "NO_FILL_NO_SIZE", "budget too small for one share")

    state, why = tradability(con, symbol)
    if state == TRADABILITY_HALTED:
        return _order(con, decision_id, symbol, "BUY", qty, price,
                      "NO_FILL_HALTED", why)
    if state == TRADABILITY_UNKNOWN:
        return _order(con, decision_id, symbol, "BUY", qty, price,
                      "NO_FILL_UNVERIFIED", why)

    gross = qty * price
    fee = gross * side
    cash = _cash(con)
    if gross + fee > cash:
        qty = int(cash / (price * (1 + side)))
        if qty <= 0:
            return _order(con, decision_id, symbol, "BUY", 0, price,
                          "NO_FILL_CASH", "insufficient cash")
        gross = qty * price
        fee = gross * side

    con.execute("UPDATE account SET cash = cash - ? WHERE id = 1", (gross + fee,))
    order = _order(con, decision_id, symbol, "BUY", qty, price, "FILLED", note)
    con.execute(
        "INSERT INTO positions (symbol, entry_price, qty, entry_cost) VALUES (?,?,?,?)",
        (symbol, price, qty, fee))
    con.execute(
        "INSERT INTO fills (order_id, symbol, side, qty, price, slippage, cost) "
        "VALUES (?,?,?,?,?,?,?)",
        (order["id"], symbol, "BUY", qty, price, 0.0, fee))
    return order


def sell(con: sqlite3.Connection, symbol: str, price: float,
         decision_id: int | None, reason: str = "exit",
         cost_rt: float | None = None) -> dict:
    """Close the open position in `symbol`."""
    side = _side(cost_rt)
    pos = con.execute(
        "SELECT id, qty, entry_price, entry_cost FROM positions "
        "WHERE symbol = ? AND closed_at IS NULL", (symbol,)).fetchone()
    if pos is None:
        return _order(con, decision_id, symbol, "SELL", 0, price,
                      "NO_FILL_NO_POSITION", "nothing to close")

    state, why = tradability(con, symbol)
    if state == TRADABILITY_HALTED:
        return _order(con, decision_id, symbol, "SELL", pos["qty"], price,
                      "NO_FILL_HALTED", why)
    # UNKNOWN must not create a permanent exit lock: preserve the intended
    # risk-reducing exit, but make the uncertainty explicit in the audit trail.
    exit_reason = (reason if state == TRADABILITY_ALLOWED else
                   f"{reason} (tradability unverified: {why})")

    gross = pos["qty"] * price
    fee = gross * side
    con.execute("UPDATE account SET cash = cash + ? WHERE id = 1", (gross - fee,))
    order = _order(con, decision_id, symbol, "SELL", pos["qty"], price,
                   "FILLED", exit_reason)
    # Use the fee actually charged at entry. Recomputing it from the exit rate
    # would silently change historical P&L when the user switches scenarios.
    entry_cost = pos["entry_cost"]
    basis = pos["entry_price"] * pos["qty"] + (entry_cost or 0.0)
    pnl = (gross - fee) - basis
    con.execute(
        "UPDATE positions SET exit_price=?, closed_at=datetime('now','localtime'), "
        "exit_cost=?, pnl=?, exit_reason=? WHERE id=?",
        (price, fee, pnl, exit_reason, pos["id"]))
    con.execute(
        "INSERT INTO fills (order_id, symbol, side, qty, price, slippage, cost) "
        "VALUES (?,?,?,?,?,?,?)",
        (order["id"], symbol, "SELL", pos["qty"], price, 0.0, fee))
    return order


def _order(con: sqlite3.Connection, decision_id: int | None, symbol: str, side: str,
           qty: int, price: float, status: str, note: str) -> dict:
    cur = con.execute(
        "INSERT INTO orders (decision_id, symbol, side, qty, ref_price, status, note) "
        "VALUES (?,?,?,?,?,?,?)",
        (decision_id, symbol, side, qty, price, status, note))
    return {"id": cur.lastrowid, "symbol": symbol, "side": side, "qty": qty,
            "price": price, "status": status, "note": note}
