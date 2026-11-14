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

from live import db
from live.config import COST_RT_MAIN

START_CASH = 1_000_000_000        # 1 billion rial, arbitrary but fixed
COST_SIDE = COST_RT_MAIN / 2      # 0.625% per side


def _halted(con: sqlite3.Connection, symbol: str) -> tuple[bool, str]:
    """True if the symbol's latest supervisor event is a halt."""
    rows = con.execute(
        "SELECT gregorian, title FROM symbol_events "
        "WHERE symbol = ? AND (title LIKE '%توقف%' OR title LIKE '%بازگشایی%') "
        "ORDER BY gregorian DESC, event_id DESC LIMIT 2", (symbol,)).fetchall()
    if not rows:
        return False, ""
    latest = rows[0]
    if "توقف" in (latest["title"] or ""):
        return True, f"halted: {latest['title'][:60]}"
    return False, ""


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

    halted, why = _halted(con, symbol)
    if halted:
        return _order(con, decision_id, symbol, "BUY", qty, price,
                      "NO_FILL_HALTED", why)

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

    halted, why = _halted(con, symbol)
    if halted:
        return _order(con, decision_id, symbol, "SELL", pos["qty"], price,
                      "NO_FILL_HALTED", why)

    gross = pos["qty"] * price
    fee = gross * side
    con.execute("UPDATE account SET cash = cash + ? WHERE id = 1", (gross - fee,))
    order = _order(con, decision_id, symbol, "SELL", pos["qty"], price, "FILLED", reason)
    # Use the fee actually charged at entry. Recomputing it from the exit rate
    # would silently change historical P&L when the user switches scenarios.
    entry_cost = pos["entry_cost"]
    basis = pos["entry_price"] * pos["qty"] + (entry_cost or 0.0)
    pnl = (gross - fee) - basis
    con.execute(
        "UPDATE positions SET exit_price=?, closed_at=datetime('now','localtime'), "
        "exit_cost=?, pnl=?, exit_reason=? WHERE id=?",
        (price, fee, pnl, reason, pos["id"]))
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
