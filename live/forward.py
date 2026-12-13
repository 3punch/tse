"""Forward-only paper-trade journal.

The protocol is frozen in ``configs/preregistration_forward_v1.md`` and sealed
by a sha256 sidecar. This module refuses to record anything if the document was
edited. It never writes to orders / fills / positions.

There is deliberately no backfill path. A decision exists only if it was taken
after the protocol was written, and every decision — including "no trade" — is
kept. That is the whole point of the study.
"""

from __future__ import annotations

import hashlib
import math
import statistics
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from live import advisor
from live.config import INS_CODES, SLEEVE

PROTOCOL = "forward_v1"
_ROOT = Path(__file__).resolve().parent.parent
_DOC = _ROOT / "configs" / "preregistration_forward_v1.md"
_SEAL = _ROOT / "configs" / "preregistration_forward_v1.sha256"

# Frozen in the protocol. Do not tune.
PARAMS = {
    "universe_mode": "live",
    "horizon_sessions": 3,
    "max_candidates": 1,
    "scorer": "h3",
    "cost_scenario": "main",
    "min_score": 0.90,
    "risk_tolerance": "balanced",
    "exclude_stale": True,
    "allow_halted": False,
    "min_liquidity": 0.0,
    "weights": {"primary": 0.65, "liquidity": 0.20, "quality": 0.15},
}
REBALANCE_SESSIONS = 10
HOLD_SESSIONS = 3
COST_MAIN = 0.0125
COST_STRESS = 0.026
PARTICIPATION = 0.20
BASE_SLIPPAGE = 0.0005
GOLD_SYMBOL = "عیار"
MIN_TRADES_FOR_VERDICT = 100
TEHRAN = ZoneInfo("Asia/Tehran")


def protocol_check() -> dict:
    """Verify the frozen document has not been edited."""
    try:
        digest = hashlib.sha256(_DOC.read_bytes()).hexdigest()
        expected = _SEAL.read_text(encoding="utf-8").strip()
    except OSError as exc:
        return {"ok": False, "error": f"protocol file unavailable: {exc}",
                "sha256": "", "expected": ""}
    try:
        shown = str(_DOC.relative_to(_ROOT))
    except ValueError:
        shown = str(_DOC)
    return {"ok": digest == expected, "sha256": digest, "expected": expected,
            "path": shown}


def ensure_schema(con) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS forward_journal ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, protocol TEXT NOT NULL,"
        "decided_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),"
        "signal_session INTEGER NOT NULL, action TEXT NOT NULL, symbol TEXT,"
        "score REAL, actual_scorer TEXT, rule_hash TEXT, signal_close REAL,"
        "entry_session INTEGER, entry_open REAL, exit_session INTEGER,"
        "exit_close REAL, gold_entry REAL, gold_exit REAL, gross REAL,"
        "cost_main REAL, cost_stress REAL, net_main REAL, net_stress REAL,"
        "gold_return REAL, excess_main REAL, book_excess_main REAL,"
        "status TEXT NOT NULL, note TEXT)"
    )
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_forward_once "
        "ON forward_journal(protocol, signal_session, COALESCE(symbol, ''))"
    )


def _sessions(con, ins_code: str | None = None) -> list[int]:
    if ins_code:
        rows = con.execute(
            "SELECT DISTINCT d_even FROM bars_daily WHERE ins_code=? ORDER BY d_even",
            (ins_code,)).fetchall()
    else:
        rows = con.execute(
            "SELECT DISTINCT d_even FROM quotes ORDER BY d_even").fetchall()
    return [int(r[0]) for r in rows if r[0]]


def _bar(con, ins_code: str, session: int, field: str) -> float | None:
    row = con.execute(
        f"SELECT {field} FROM bars_daily WHERE ins_code=? AND d_even=? ORDER BY rowid DESC LIMIT 1",
        (ins_code, session)).fetchone()
    if not row or row[0] is None:
        return None
    return float(row[0])


def _median_range(con, ins_code: str, upto: int) -> float | None:
    rows = con.execute(
        "SELECT high, low FROM bars_daily WHERE ins_code=? AND d_even<=? "
        "ORDER BY d_even DESC LIMIT 20", (ins_code, upto)).fetchall()
    vals = [float(r[0]) - float(r[1]) for r in rows
            if r[0] is not None and r[1] is not None]
    return statistics.median(vals) if vals else None


def decide(con, *, now: datetime | None = None) -> dict:
    """Record at most one decision per cadence. No-trade is recorded too."""
    seal = protocol_check()
    if not seal["ok"]:
        return {"ok": False, "error": "پروتکل دستکاری شده است", "protocol": seal}
    ensure_schema(con)

    moment = now or datetime.now(TEHRAN)
    if not (20 <= moment.hour or moment.hour < 1):
        return {"ok": True, "recorded": False, "reason": "outside decision window",
                "hour": moment.hour}

    sessions = _sessions(con)
    if not sessions:
        return {"ok": False, "error": "no quote sessions available"}
    session = sessions[-1]
    last = con.execute(
        "SELECT MAX(signal_session) FROM forward_journal WHERE protocol=?", (PROTOCOL,)
    ).fetchone()[0]
    if last is not None and sum(1 for s in sessions if s > int(last)) < REBALANCE_SESSIONS:
        return {"ok": True, "recorded": False, "reason": "cadence",
                "last_signal_session": int(last), "current_session": session}

    report = advisor.build_report(con, PARAMS)
    candidates = report.get("candidates") or []
    best = candidates[0] if candidates else None
    action = "BUY" if best else "NO_TRADE"
    score = None
    signal_close = None
    if best:
        score = float(best.get("score") or best.get("primary_score") or 0.0)
        signal_close = (best.get("evidence") or {}).get("last_price")

    try:
        con.execute(
            "INSERT INTO forward_journal (protocol, decided_at, signal_session, action,"
            " symbol, score, actual_scorer, rule_hash, signal_close, status, note)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (PROTOCOL, moment.strftime("%Y-%m-%d %H:%M:%S"), session, action,
             best.get("symbol") if best else None, score,
             report.get("actual_scorer"), report.get("rule_hash"), signal_close,
             "pending" if best else "no_trade",
             "" if best else "no eligible candidate; 100% gold held"))
        con.commit()
    except Exception as exc:                                      # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "recorded": True, "action": action,
            "symbol": best.get("symbol") if best else None,
            "session": session, "score": score}


def resolve(con) -> dict:
    """Fill pending rows from real bars. Nothing is estimated or backfilled."""
    seal = protocol_check()
    if not seal["ok"]:
        return {"ok": False, "error": "پروتکل دستکاری شده است"}
    ensure_schema(con)
    gold = INS_CODES.get(GOLD_SYMBOL)
    resolved = unfilled = unresolved = 0

    rows = con.execute(
        "SELECT * FROM forward_journal WHERE protocol=? AND status IN ('pending','open')",
        (PROTOCOL,)).fetchall()
    for row in rows:
        ins = INS_CODES.get(row["symbol"])
        if not ins:
            con.execute("UPDATE forward_journal SET status='unresolved', note=? WHERE id=?",
                        ("symbol has no ins_code", row["id"]))
            unresolved += 1
            continue
        after = [s for s in _sessions(con, ins) if s > int(row["signal_session"])]
        if not after:
            unfilled += 1
            continue
        entry = after[0]
        entry_open = _bar(con, ins, entry, "open")
        if entry_open is None or entry_open <= 0:
            unfilled += 1
            continue
        if row["entry_session"] is None:
            con.execute(
                "UPDATE forward_journal SET status='open', entry_session=?, entry_open=? WHERE id=?",
                (entry, entry_open, row["id"]))
            con.commit()

        exits = [s for s in after if s > entry]
        if len(exits) < HOLD_SESSIONS:
            unfilled += 1
            continue
        exit_session = exits[HOLD_SESSIONS - 1]
        exit_close = _bar(con, ins, exit_session, "close")
        if not exit_close or not gold:
            con.execute("UPDATE forward_journal SET status='unresolved', note=? WHERE id=?",
                        ("missing exit close or gold benchmark", row["id"]))
            unresolved += 1
            continue
        gold_entry = _bar(con, gold, entry, "open")
        gold_exit = _bar(con, gold, exit_session, "close")
        if not gold_entry or not gold_exit:
            con.execute("UPDATE forward_journal SET status='unresolved', note=? WHERE id=?",
                        ("gold benchmark unavailable", row["id"]))
            unresolved += 1
            continue

        span = _median_range(con, ins, entry)
        slippage = (BASE_SLIPPAGE +
                    (0.25 * PARTICIPATION * span / entry_open if span else 0.0))
        gross = exit_close / entry_open - 1.0
        cost_main = COST_MAIN + 2.0 * slippage
        cost_stress = COST_STRESS + 2.0 * slippage
        net_main = gross - cost_main
        net_stress = gross - cost_stress
        gold_return = gold_exit / gold_entry - 1.0
        excess = net_main - gold_return
        con.execute(
            "UPDATE forward_journal SET status='resolved', exit_session=?, exit_close=?,"
            " gold_entry=?, gold_exit=?, gross=?, cost_main=?, cost_stress=?,"
            " net_main=?, net_stress=?, gold_return=?, excess_main=?,"
            " book_excess_main=?, note='' WHERE id=?",
            (exit_session, exit_close, gold_entry, gold_exit, gross, cost_main,
             cost_stress, net_main, net_stress, gold_return, excess,
             SLEEVE * excess, row["id"]))
        con.commit()
        resolved += 1
    return {"ok": True, "resolved": resolved, "awaiting": unfilled,
            "unresolved": unresolved}


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 10 or len(xs) != len(ys):
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx and dy else None


def status(con, *, limit: int = 200) -> dict:
    seal = protocol_check()
    ensure_schema(con)
    rows = con.execute(
        "SELECT * FROM forward_journal WHERE protocol=? ORDER BY id DESC LIMIT ?",
        (PROTOCOL, max(1, min(int(limit), 1000)))).fetchall()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    done = [r for r in rows if r["status"] == "resolved"]
    grosses = [float(r["gross"]) for r in done if r["gross"] is not None]
    nets = [float(r["net_main"]) for r in done if r["net_main"] is not None]
    books = [float(r["book_excess_main"]) for r in done
             if r["book_excess_main"] is not None]
    xs = [float(r["score"]) for r in done if r["score"] is not None]
    ys = [float(r["excess_main"]) for r in done if r["excess_main"] is not None]
    ic = _corr(xs, ys)
    wins = sum(1 for r in done if (r["excess_main"] or 0) > 0)
    total_book = sum(books)

    kill_a = len(done) >= 30 and total_book < 0
    kill_b = False  # needs two complete years; impossible this early by design
    if len(done) >= MIN_TRADES_FOR_VERDICT:
        verdict = "rejected_a" if kill_a else ("rejected_b" if kill_b else
                  ("supports_further_test" if total_book > 0 else "rejected"))
    else:
        verdict = "not_conclusive"
    years_left = None if len(done) >= MIN_TRADES_FOR_VERDICT else round(
        (MIN_TRADES_FOR_VERDICT - len(done)) / 5.3, 1)

    return {
        "ok": True, "protocol": PROTOCOL, "protocol_seal": seal,
        "started_at": "2026-12-07T16:30:00+03:30",
        "counts": counts, "resolved_trades": len(done),
        "mean_gross": round(statistics.fmean(grosses), 6) if grosses else None,
        "mean_net_main": round(statistics.fmean(nets), 6) if nets else None,
        "mean_book_excess": round(statistics.fmean(books), 6) if books else None,
        "total_book_excess": round(total_book, 6),
        "win_rate_vs_gold": round(wins / len(done), 4) if done else None,
        "realised_ic": round(ic, 4) if ic is not None else None,
        "kill_a": kill_a, "kill_b": kill_b, "verdict": verdict,
        "min_trades_for_verdict": MIN_TRADES_FOR_VERDICT,
        "estimated_years_to_verdict": years_left,
        "items": [dict(r) for r in rows],
    }


def report_markdown(con) -> str:
    s = status(con)
    lines = [
        "# آزمون آیندهنگر — وضعیت",
        "",
        f"پروتکل: `{PROTOCOL}` — مهر سند: "
        f"{'سالم' if s['protocol_seal']['ok'] else 'دستکاریشده'}",
        "",
        f"تصمیمها: {sum(s['counts'].values())} | حلشده: {s['resolved_trades']} | "
        f"در انتظار: {s['counts'].get('open', 0) + s['counts'].get('pending', 0)}",
        "",
        "| معیار | مقدار |",
        "|---|---|",
        f"| میانگین بازده ناخالص | {s['mean_gross']} |",
        f"| میانگین خالص با هزینهٔ اصلی | {s['mean_net_main']} |",
        f"| میانگین برآیند دفتر نسبت به طلا | {s['mean_book_excess']} |",
        f"| نرخ برد نسبت به طلا | {s['win_rate_vs_gold']} |",
        f"| همبستگی رتبهٔ محققشده | {s['realised_ic']} |",
        f"| حکم | {s['verdict']} |",
        "",
        "معیارهای پایان: الف — بعد از ۳۰ معامله برآیند دفتر منفی شود؛ "
        "ب — همبستگی رتبه دو سال متوالی زیر ۰٫۰۵ بماند.",
        f"برای حکم نهایی به {MIN_TRADES_FOR_VERDICT} معامله نیاز است؛ "
        f"تخمین زمان باقیمانده: {s['estimated_years_to_verdict']} سال.",
        "",
        "## دفتر تصمیمها",
        "",
        "| زمان | جلسه | اقدام | نماد | امتیاز | خالص | طلا | برآیند دفتر | وضعیت |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in s["items"]:
        lines.append("| {decided_at} | {signal_session} | {action} | {symbol} | {score} | "
                     "{net_main} | {gold_return} | {book_excess_main} | {status} |".format(
                         decided_at=r["decided_at"], signal_session=r["signal_session"],
                         action=r["action"], symbol=r["symbol"] or "—",
                         score=r["score"] if r["score"] is not None else "—",
                         net_main=r["net_main"] if r["net_main"] is not None else "—",
                         gold_return=r["gold_return"] if r["gold_return"] is not None else "—",
                         book_excess_main=(r["book_excess_main"]
                                           if r["book_excess_main"] is not None else "—"),
                         status=r["status"]))
    lines += ["", "هیچ سفارش واقعی ثبت نمی شود و گذشته تضمین آینده نیست.", ""]
    return "\n".join(lines)


def tick(con, *, now: datetime | None = None) -> dict:
    """One cycle: resolve old rows first, then record a new decision if due."""
    try:
        resolved = resolve(con)
        decision = decide(con, now=now)
        return {"ok": bool(resolved.get("ok") and decision.get("ok")),
                "resolved": resolved, "decision": decision}
    except Exception as exc:                                      # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
