"""Decision engine: score → decide → paper order → fill.

Runs as a thread inside the web app, so one command starts the whole system.

Each cycle:
  1. refresh quotes for the 20 names
  2. score the universe (see live/scorer.py — currently the momentum baseline)
  3. exit positions held for HOLD_SESSIONS or more
  4. enter the single best name if it clears the quantile threshold
  5. write a `decisions` row for EVERY evaluation, including rejections

Rejections are the point. A log that only records trades cannot show whether the
gate works — you need to see what was turned down and why.

Deliberately absent: any path that could place a real order. There is no broker
credential in this project and none should be added.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime

from live import broker, db, events, llm_agent, runtime, safety, scorer
from live.config import HORIZON, POLL_SECONDS, UNIVERSE
from live.sources import tsetmc

log = logging.getLogger(__name__)

_lock = threading.Lock()
# News inference is network-bound and can take minutes; it must never run under
# `_lock`, which guards the price/decision path. This second lock keeps two news
# ticks from overlapping instead (the loop and /api/cycle can both fire).
_news_lock = threading.Lock()
_state = {"last_cycle": None, "cycle_n": 0, "last_error": None, "running": False,
          "last_news": None, "news_fetched": 0, "events_added": 0,
          # Per-source health. Populated by news_tick(); kept in memory on
          # purpose — this is operational telemetry, not history, and it must
          # not add a write to the news path.
          "news_sources": {},
          "news_sources_ok": 0,
          "news_sources_failed": 0,
          # Configured preference vs the backend that actually ran. Reporting
          # only the configured value hid an eleven-day lexicon-only fallback.
          "news_backend_configured": None,
          "news_backend_actual": None,
          "news_backend_counts": {},
          "news_backend_reason": None,
          "news_backend_degraded": False,
          "news_tick": None}

NEWS_EVERY = 600          # seconds between news refreshes (10 min)
# Set TSE_ENGINE_COLLECT=0 when the standalone collector service
# (live/collector.py, docker-compose `collector`) owns quote writes;
# the cycle then scores/decides from the DB the collector filled.
COLLECT_IN_CYCLE = os.environ.get("TSE_ENGINE_COLLECT", "1") == "1"
EVENTS_PER_CYCLE = 80     # bound the LLM work inside one cycle
NEWS_BUDGET_S = 240       # hard wall-clock ceiling for the whole news tick


def state() -> dict:
    return dict(_state)


def _merge_source_health(reports: list[dict], stamp: str) -> None:
    """Fold this tick's per-source results into the running health map.

    A source that answers but has nothing new is healthy, not failed. Only an
    actual error clears `last_ok_at`, so a quiet channel is never mistaken for
    a broken one — and a broken one can no longer hide behind `verbose=False`.
    """
    health = dict(_state["news_sources"])
    for report in reports:
        for src in report.get("sources", []):
            name = src["name"]
            prev = health.get(name, {})
            ok = src["status"] in ("ok", "empty")
            health[name] = {
                "kind": src.get("kind"),
                "status": src["status"],
                "last_attempt_at": stamp,
                "last_ok_at": stamp if ok else prev.get("last_ok_at"),
                "last_error": None if ok else src.get("error"),
                "new": src.get("new", 0),
                "path": src.get("path"),
                "fallback_reason": src.get("fallback_reason"),
            }
    _state["news_sources"] = health
    _state["news_sources_ok"] = sum(
        1 for v in health.values() if v["status"] in ("ok", "empty"))
    _state["news_sources_failed"] = sum(
        1 for v in health.values() if v["status"] not in ("ok", "empty"))


def news_tick(force: bool = False) -> dict:
    """Pull fresh headlines and label the unprocessed ones.

    Kept out of the price path on a longer cadence: measured inference is ~11 s
    per headline, so labelling is bounded per cycle rather than unbounded.
    Without this the dashboard would show a news feed that silently stops
    updating — which is exactly what happened before it was added (227
    unlabelled rows).

    Runs under its own lock and outside `engine._lock`, so a slow model can
    never stall the trading path.
    """
    now = time.time()
    if not force and _state["last_news"] and now - _state["last_news"] < NEWS_EVERY:
        return {"fetched": 0, "events": 0, "skipped": True}
    if not _news_lock.acquire(blocking=False):
        # A tick is already in flight (loop vs /api/cycle). Never run two.
        return {"fetched": 0, "events": 0, "skipped": True,
                "reason": "news tick already running"}
    try:
        return _news_tick_locked()
    finally:
        _news_lock.release()


def _news_tick_locked() -> dict:
    from live.sources import rss, telegram_web

    # The news tick has a hard wall-clock ceiling. Without one, a slow feed or a
    # hung model stalls the whole cycle: the first run after a restart sat in here
    # for nine minutes because each headline was paying a 120 s model timeout, and
    # the dashboard looked alive while the engine had not finished a single cycle.
    t_news = time.time()
    fetched = 0
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    reports: list[dict] = []

    def remaining() -> float:
        return NEWS_BUDGET_S - (time.time() - t_news)

    if remaining() > 20:
        try:
            report = telegram_web.fetch_detailed(
                telegram_web.CHANNELS["market"], verbose=False)
            reports.append(report)
            fetched += report["new"]
        except Exception as e:                                    # noqa: BLE001
            _state["last_error"] = f"telegram: {type(e).__name__}: {e}"
    if remaining() > 20:
        try:
            report = rss.fetch_detailed(verbose=False)
            reports.append(report)
            fetched += report["new"]
        except Exception as e:                                    # noqa: BLE001
            _state["last_error"] = f"rss: {type(e).__name__}: {e}"

    if reports:
        _merge_source_health(reports, stamp)

    added = 0
    backend_cfg = None
    outcome: dict = {}
    budget_left = remaining()
    # Hand the remaining wall clock to the extractor. It enforces a real
    # deadline and reserves its own write margin; the old `budget_left / 1.5`
    # item count assumed 1.5 s per headline when the measured cost is ~11 s,
    # which would have run 80 items (≈880 s) against a 150 s budget.
    if budget_left > events.EVENTS_WRITE_MARGIN_S:
        try:
            backend_cfg = runtime.resolve()["news_backend"]
            outcome = events.run_detailed(backend_cfg, limit=EVENTS_PER_CYCLE,
                                          budget_s=budget_left)
            added = outcome["stored"]
        except Exception as e:                                    # noqa: BLE001
            _state["last_error"] = f"events: {type(e).__name__}: {e}"

    # Report execution, never configuration.
    counts = outcome.get("backends") or {}
    processed = int(outcome.get("processed") or 0)
    if not processed:
        actual = "none"
    else:
        # On a tie prefer `lexicon`: never overstate model coverage. The full
        # breakdown is published alongside as `news_backend_counts`.
        actual = (max(counts, key=lambda k: (counts[k], k == "lexicon"))
                  if counts else "none")
    _state["news_backend_configured"] = backend_cfg
    _state["news_backend_actual"] = actual
    _state["news_backend_counts"] = counts
    _state["news_backend_reason"] = outcome.get("fallback_reason") or None
    # `auto` means "use a model if one is available". If it is not, say so
    # instead of quietly reporting a successful tick.
    _state["news_backend_degraded"] = bool(
        processed and actual == "lexicon"
        and backend_cfg in ("auto", "ollama", "llm"))
    _state["news_tick"] = {
        "at": stamp, "fetched": fetched, "events": added,
        "processed": processed,
        "skipped": int(outcome.get("skipped") or 0),
        "failed": int(outcome.get("failed") or 0),
        "duplicates": int(outcome.get("duplicates") or 0),
        "backends": counts,
        "elapsed": outcome.get("elapsed"),
    }

    _state["last_news"] = time.time()
    _state["news_fetched"] = fetched
    _state["events_added"] = added
    return {"fetched": fetched, "events": added, "skipped": False,
            "elapsed": round(time.time() - t_news, 1)}


def _latest_price(con, symbol: str) -> float | None:
    row = con.execute(
        "SELECT q.last FROM quotes q JOIN instruments i USING(ins_code) "
        "WHERE i.symbol = ? ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1",
        (symbol,)).fetchone()
    return float(row["last"]) if row and row["last"] else None


def _held_sessions(con, symbol: str) -> int:
    """Distinct trade dates elapsed since the position opened."""
    row = con.execute(
        "SELECT COUNT(DISTINCT d_even) n FROM quotes "
        "WHERE d_even > (SELECT CAST(strftime('%Y%m%d', opened_at) AS INTEGER) "
        "                FROM positions WHERE symbol=? AND closed_at IS NULL "
        "                ORDER BY id DESC LIMIT 1)", (symbol,)).fetchone()
    return int(row["n"] or 0) if row else 0


def _record(con, **kw) -> int:
    cur = con.execute(
        # decided_at is passed explicitly. The table was created with
        # DEFAULT (datetime('now')) which is UTC, so rows landed 3.5 h behind
        # local time. SQLite cannot alter a column DEFAULT without rebuilding
        # the table, so override it at the call site instead.
        "INSERT INTO decisions (decided_at, session_date, symbol, score_raw, score_cal,"
        " threshold, expected_excess, cost, gate_passed, sleeve, action, reason,"
        " rule_hash, llm_event, llm_veto) "
        "VALUES (datetime('now','localtime'),?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kw.get("session_date"), kw.get("symbol"), kw.get("score_raw"),
         kw.get("score_cal"), kw.get("threshold"), kw.get("expected_excess"),
         kw.get("cost"), kw.get("gate_passed"), kw.get("sleeve"),
         kw.get("action"), kw.get("reason"), kw.get("rule_hash"),
         kw.get("llm_event"), kw.get("llm_veto", 0)))
    return cur.lastrowid


def _heuristic_entry(best, threshold: float, trading: bool,
                     may_decide: bool, why: str) -> tuple[str, str, str]:
    """The previous explicit entry rule, kept as fallback and audit baseline."""
    symbol = str(best["symbol"])
    if not may_decide:
        return "HOLD", symbol, why
    if float(best["score"]) < threshold:
        return ("REJECT", symbol,
                f"score {float(best['score']):.2f} below threshold {threshold:.2f}")
    if not trading:
        return "OBSERVE", symbol, f"would BUY: {best['detail']} (trading disabled)"
    return "BUY", symbol, str(best["detail"])


def _execute_entry(con, *, today: str, action: str, symbol: str,
                   score_row, threshold: float, rule: str, sleeve: float,
                   cost_rt: float, result: dict, reason: str | None = None,
                   llm_event: str | None = None, llm_veto: int = 0) -> None:
    """Write one final entry decision through the existing audit/broker path."""
    score = float(score_row["score"])
    detail = str(score_row.get("detail", ""))
    if action == "HOLD":
        marked = con.execute(
            "SELECT 1 FROM decisions WHERE session_date = ? "
            "AND action = 'HOLD' LIMIT 1", (today,)).fetchone()
        if marked is None:
            _record(con, session_date=today, symbol=symbol, score_raw=score,
                    threshold=threshold, action="HOLD", gate_passed=0,
                    sleeve=sleeve, reason=reason or "cadence", rule_hash=rule,
                    llm_event=llm_event, llm_veto=llm_veto)
        result["held_by_cadence"] = True
        return
    if action == "REJECT":
        _record(con, session_date=today, symbol=symbol, score_raw=score,
                threshold=threshold, action="REJECT", gate_passed=0,
                sleeve=sleeve, reason=reason or "rejected", rule_hash=rule,
                llm_event=llm_event, llm_veto=llm_veto)
        result["rejected"] += 1
        return
    if action == "OBSERVE":
        _record(con, session_date=today, symbol=symbol, score_raw=score,
                threshold=threshold, expected_excess=score - 0.5,
                cost=cost_rt, gate_passed=1, sleeve=sleeve, action="OBSERVE",
                reason=reason or f"would BUY: {detail} (trading disabled)",
                rule_hash=rule, llm_event=llm_event, llm_veto=llm_veto)
        result["observed"] = symbol
        return
    if action == "BUY":
        state, why = broker.tradability(con, symbol)
        if state != broker.TRADABILITY_ALLOWED:
            _execute_entry(con, today=today, action="REJECT", symbol=symbol,
                           score_row=score_row, threshold=threshold, rule=rule,
                           sleeve=sleeve, cost_rt=cost_rt, result=result,
                           reason=f"tradability {state}: {why}",
                           llm_event=llm_event, llm_veto=llm_veto)
            return
        px = _latest_price(con, symbol)
        if not px:
            _execute_entry(con, today=today, action="REJECT", symbol=symbol,
                           score_row=score_row, threshold=threshold, rule=rule,
                           sleeve=sleeve, cost_rt=cost_rt, result=result,
                           reason="no latest price", llm_event=llm_event,
                           llm_veto=llm_veto)
            return
        did = _record(con, session_date=today, symbol=symbol, score_raw=score,
                      threshold=threshold, expected_excess=score - 0.5,
                      cost=cost_rt, gate_passed=1, sleeve=sleeve, action="BUY",
                      reason=reason or detail, rule_hash=rule,
                      llm_event=llm_event, llm_veto=llm_veto)
        o = broker.buy(con, symbol, px, sleeve, did, detail, cost_rt=cost_rt)
        result["entered"].append({"symbol": symbol, "order": o})


def cycle(verbose: bool = True, llm_client=None, at=None) -> dict:
    """One full evaluation. Safe to call repeatedly.

    ``llm_client`` is injectable for hermetic tests; production uses the
    Ollama-backed default in llm_agent.propose(). ``at`` is an optional aware
    datetime for deterministic freshness checks in tests.

    The trading work runs first and is never blocked by news: a cold model load
    is ~52 s (budgeted up to 150 s), and news must not sit in front of the
    decision path. News runs afterwards, outside ``_lock``, on every exit path —
    including the early returns for stale data and missing scores.
    """
    t0 = time.time()
    result = _cycle_trading(llm_client, at)
    news = _news_after_trading()
    result["news"] = news
    if verbose:
        log.info("cycle %s scorer=%s entered=%s exited=%s rejected=%s news=%s/%s (%.1fs)",
                 _state["cycle_n"], result.get("scorer"), len(result["entered"]),
                 len(result["exited"]), result["rejected"], news.get("fetched"),
                 news.get("events"), time.time() - t0)
    return result


def _news_after_trading() -> dict:
    """Run the news tick outside the trading lock. Never raises."""
    try:
        return news_tick()
    except Exception as e:                                        # noqa: BLE001
        _state["last_error"] = f"news tick: {type(e).__name__}: {e}"
        return {"fetched": 0, "events": 0, "skipped": True,
                "reason": f"news tick failed: {type(e).__name__}"}


def _cycle_trading(llm_client=None, at=None) -> dict:
    with _lock:
        db.init()
        t0 = time.time()
        result = {"entered": [], "exited": [], "rejected": 0, "scorer": None,
                  "freshness": None}
        cfg = runtime.resolve()
        result["config"] = {
            "decision_mode": cfg["decision_mode"],
            "scorer_requested": cfg["scorer"],
            "quantile": cfg["quantile"],
            "sleeve": cfg["sleeve"],
            "trading_enabled": cfg["trading_enabled"],
            "cost_scenario": cfg["cost_scenario"],
            "rebalance_sessions": cfg["rebalance_sessions"],
            "news_backend": cfg["news_backend"],
        }

        # 1. prices — collected in-cycle unless an external collector
        #    service owns quote writes (TSE_ENGINE_COLLECT=0).
        if COLLECT_IN_CYCLE:
            with db.connect() as con:
                cache = {r["symbol"]: r["ins_code"]
                         for r in con.execute("SELECT symbol, ins_code FROM instruments")}
            rows = tsetmc.snapshot(UNIVERSE, ins_codes=cache)
            ok = [r for r in rows if "error" not in r]
            with db.session() as con:
                for r in ok:
                    con.execute(
                        "INSERT INTO instruments (ins_code, symbol, name, last_seen) "
                        "VALUES (?,?,?,datetime('now','localtime')) "
                        "ON CONFLICT(ins_code) DO UPDATE SET last_seen=excluded.last_seen",
                        (r["ins_code"], r["symbol"], r.get("name")))
                    con.execute(
                        "INSERT OR IGNORE INTO quotes (ins_code,d_even,h_even,open,high,low,"
                        "close,last,ref,volume,value,trade_count,state) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (r["ins_code"], int(r["d_even"] or 0), int(r["h_even"] or 0),
                         r["open"], r["high"], r["low"], r["close"], r["last"], r["ref"],
                         r["volume"], r["value"], r["trade_count"], r["state"]))
                con.execute("INSERT INTO collect_log (started_at,elapsed_s,n_ok,n_err) "
                            "VALUES (datetime('now','localtime'),?,?,?)",
                            (round(time.time() - t0, 2), len(ok), len(rows) - len(ok)))

        else:
            result["quotes_source"] = "external_collector"

        # 2. freshness gate — never score or decide on yesterday's data.
        with db.connect() as con:
            freshness = scorer.price_freshness(con, at=at)
        _state["freshness"] = freshness
        result["freshness"] = freshness
        if not freshness["ok"]:
            _state["last_error"] = f"stale market data: {freshness['reason']}"
            result["halted"] = "STALE_DATA"
            return result

        # 3. score — honour the user's scorer choice, but record what actually ran
        with db.connect() as con:
            scores, scorer_name = scorer.score(
                con, prefer=cfg["scorer"],
                as_of=freshness["expected_session"])
        result["scorer"] = scorer_name
        # The audit trail must record the rule that RAN, not the one that was
        # merely available. score() falls back to momentum when the model cannot
        # load; scorer.rule_hash() with no argument would still say "h3".
        rule = scorer.live_rule_hash(scorer_name)
        result["rule_hash"] = rule
        if scores.empty:
            _state["last_error"] = "no scores — not enough price history"
            return result
        thr = scorer.threshold(scores, cfg["quantile"])
        sleeve = cfg["sleeve"]
        trading = cfg["trading_enabled"]
        cost_rt = cfg["cost_rt"]
        today = datetime.now().strftime("%Y-%m-%d")

        with db.session() as con:
            # 3. exits — short write transaction. The LLM call below must
            # never run while a write transaction is open: it can block every
            # read endpoint for its full timeout on the bind-mounted DB.
            exit_candidates = []
            with db.connect() as con:
                for p in con.execute(
                        "SELECT symbol FROM positions WHERE closed_at IS NULL"):
                    sym = p["symbol"]
                    held = _held_sessions(con, sym)
                    px = _latest_price(con, sym)
                    if px is not None and held >= HORIZON:
                        exit_candidates.append({"symbol": sym, "px": px,
                                                "held": held})
            with db.session() as con:
                for e in exit_candidates:
                    sym = e["symbol"]
                    if not trading:
                        _record(con, session_date=today, symbol=sym,
                                action="OBSERVE",
                                reason=f"would SELL: held {e['held']} sessions >= {HORIZON}",
                                rule_hash=rule, sleeve=sleeve, gate_passed=1)
                        continue
                    did = _record(con, session_date=today, symbol=sym,
                                  action="SELL",
                                  reason=f"held {e['held']} sessions >= {HORIZON}",
                                  rule_hash=rule, sleeve=sleeve, gate_passed=1)
                    o = broker.sell(con, sym, e["px"], did, f"horizon {HORIZON}",
                                    cost_rt=cost_rt)
                    result["exited"].append({"symbol": sym, "order": o})

            # 4. entry state — read-only, then LLM outside any write transaction
            context = None
            llm_decision = None
            with db.connect() as con:
                still_open = con.execute(
                    "SELECT COUNT(*) n FROM positions "
                    "WHERE closed_at IS NULL").fetchone()["n"]
                may_decide, why = runtime.should_decide(
                    con, today, cfg["rebalance_sessions"])
                open_position = None
                if still_open:
                    pos = con.execute(
                        "SELECT symbol, opened_at, entry_price FROM positions "
                        "WHERE closed_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
                    if pos:
                        open_position = {
                            "symbol": pos["symbol"],
                            "held_sessions": _held_sessions(con, pos["symbol"]),
                            "entry_price": float(pos["entry_price"]),
                        }
                mode = cfg.get("decision_mode", "llm")
                if mode == "llm" and may_decide:
                    context = llm_agent.build_context(
                        con, scores, scorer_name, cfg,
                        {"may_decide": may_decide, "reason": why}, open_position)
                    candidates = [c["symbol"] for c in context["candidates"]]
                    if open_position:
                        candidates.append(open_position["symbol"])
                    tradability = {
                        s: broker.tradability(
                            con, s,
                            expected_session=freshness["expected_session"])
                        for s in set(candidates)
                    }
                    halted = {
                        s: (t[0] == broker.TRADABILITY_HALTED, t[1])
                        for s, t in tradability.items()
                    }
            result["cadence"] = {"may_decide": may_decide, "reason": why}

            llm_event = None
            llm_veto = 0
            final_action = None
            symbol = str(scores.iloc[0]["symbol"])
            reason = why
            score_row = scores.iloc[0]

            if context is not None:
                llm_result = llm_agent.propose(context, client=llm_client)
                llm_decision = safety.enforce(
                    llm_result.proposal, context, cfg,
                    halted_fn=lambda s: halted.get(s, (False, "")),
                    tradability_fn=lambda s: tradability.get(
                        s, (broker.TRADABILITY_UNKNOWN, "no tradability data")),
                    audit_in=llm_result.audit)
                llm_event = json.dumps(llm_decision["audit"], ensure_ascii=False)
                llm_veto = int(llm_decision["vetoed"])
                result["llm"] = {
                    "status": llm_decision["audit"].get("status"),
                    "final_action": llm_decision["final_action"],
                    "vetoed": bool(llm_decision["vetoed"]),
                    "decision_rule": llm_decision["decision_rule"],
                }
                if llm_decision["final_action"] == "HEURISTIC_FALLBACK":
                    final_action, symbol, reason = _heuristic_entry(
                        scores.iloc[0], thr, trading, may_decide, why)
                else:
                    final_action = llm_decision["final_action"]
                    proposed = (llm_result.proposal or {}).get("symbol")
                    symbol = str(proposed) if proposed else symbol
                    reason = llm_decision["reason"]
                    rows = scores[scores["symbol"] == symbol]
                    if not rows.empty:
                        score_row = rows.iloc[0]
            else:
                final_action, symbol, reason = _heuristic_entry(
                    scores.iloc[0], thr, trading, may_decide, why)

            # 5. entry write — short transaction only
            with db.session() as con:
                _execute_entry(con, today=today, action=final_action,
                               symbol=symbol, score_row=score_row,
                               threshold=thr, rule=rule, sleeve=sleeve,
                               cost_rt=cost_rt, result=result, reason=reason,
                               llm_event=llm_event, llm_veto=llm_veto)

        _state["last_cycle"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _state["cycle_n"] += 1
        # The per-cycle log line is emitted by cycle() after news has run, so it
        # can report the news counts without waiting for them here.
        return result


def loop(stop: threading.Event | None = None, seconds: int = POLL_SECONDS) -> None:
    """Background loop. Wrapped in try/except so one bad cycle cannot kill it."""
    _state["running"] = True
    while not (stop and stop.is_set()):
        try:
            cycle()
        except Exception as e:                                    # noqa: BLE001
            _state["last_error"] = f"{type(e).__name__}: {e}"
            log.warning("cycle failed: %s", _state["last_error"])
        for _ in range(seconds):
            if stop and stop.is_set():
                break
            time.sleep(1)
    _state["running"] = False


if __name__ == "__main__":
    print(cycle())
