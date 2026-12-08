"""Focused tests for centralized freshness-coverage and tradability logic."""

from __future__ import annotations

from live import advisor, api, broker, db, product, safety, scorer

SESSION = 20261201
SYM = "فولاد"


def _current_session(tmp_path):
    probe = tmp_path / "probe.db"
    db.init(probe)
    with db.connect(probe) as con:
        return int(scorer.price_freshness(con)["expected_session"])


def _seed(tmp_path, *, state="مجاز", d_even=SESSION, volume=100.0,
          event=None, price=100.0):
    path = tmp_path / "paper.db"
    db.init(path)
    with db.session(path) as con:
        con.execute(
            "INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
            ("code-foolad", SYM, "فولاد مبارکه"))
        if d_even is not None:
            con.execute(
                "INSERT INTO quotes (ins_code,d_even,h_even,open,high,low,"
                " close,last,ref,volume,value,trade_count,state)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("code-foolad", d_even, 120000, price, price + 1, price - 1,
                 price, price, price, volume, price * max(volume, 1), 1, state))
        if event is not None:
            gregorian, title = event
            con.execute(
                "INSERT INTO symbol_events"
                " (event_id,symbol,event_type,gregorian,title,fetched_at)"
                " VALUES (?,?,?,?,?,datetime('now'))",
                ("evt-1", SYM, "supervisor_message", gregorian, title))
        con.execute("INSERT OR REPLACE INTO account (id,cash,start_cash)"
                    " VALUES (1,?,?)", (1e9, 1e9))
    return path


def _trad(path):
    with db.connect(path) as con:
        return broker.tradability(con, SYM, expected_session=SESSION)


def test_current_permitted_quote_is_allowed(tmp_path):
    assert _trad(_seed(tmp_path)) == (broker.TRADABILITY_ALLOWED, "quote state مجاز")


def test_current_suspended_quote_is_halted(tmp_path):
    state, _ = _trad(_seed(tmp_path, state="ممنوع-متوقف"))
    assert state == broker.TRADABILITY_HALTED


def test_prohibited_marker_without_exact_state_is_halted(tmp_path):
    state, _ = _trad(_seed(tmp_path, state="ممنوع"))
    assert state == broker.TRADABILITY_HALTED


def test_missing_quote_is_unknown(tmp_path):
    state, _ = _trad(_seed(tmp_path, d_even=None))
    assert state == broker.TRADABILITY_UNKNOWN


def test_stale_quote_is_unknown(tmp_path):
    state, _ = _trad(_seed(tmp_path, d_even=20261130))
    assert state == broker.TRADABILITY_UNKNOWN


def test_empty_state_is_unknown(tmp_path):
    state, _ = _trad(_seed(tmp_path, state=""))
    assert state == broker.TRADABILITY_UNKNOWN


def test_unknown_state_is_unknown(tmp_path):
    state, _ = _trad(_seed(tmp_path, state="وضعیت جدید"))
    assert state == broker.TRADABILITY_UNKNOWN


def test_newer_halt_event_vetoes(tmp_path):
    state, _ = _trad(_seed(tmp_path, event=("2026-12-01", "توقف نماد")))
    assert state == broker.TRADABILITY_HALTED


def test_newer_resume_event_allows(tmp_path):
    state, _ = _trad(_seed(tmp_path, event=("2026-12-01", "بازگشایی نماد")))
    assert state == broker.TRADABILITY_ALLOWED


def test_old_halt_event_does_not_permanently_halt(tmp_path):
    state, _ = _trad(_seed(tmp_path, event=("2026-01-01", "توقف نماد")))
    assert state == broker.TRADABILITY_ALLOWED


def test_zero_volume_alone_is_not_halt(tmp_path):
    state, _ = _trad(_seed(tmp_path, volume=0))
    assert state == broker.TRADABILITY_ALLOWED


def test_safety_rejects_buy_for_halted_and_unknown():
    cfg = {"trading_enabled": True, "horizon_sessions": 3,
           "sleeve": 0.25, "cost_rt": 0.0125}
    ctx = {
        "trading_enabled": True, "horizon_sessions": 3,
        "cadence": {"may_decide": True, "reason": "ok"}, "flat": True,
        "open_position": None,
        "candidates": [{"rank": 1, "symbol": SYM, "score": 0.95,
                        "detail": "x"}],
        "threshold": 0.90, "sleeve": 0.25, "cost_rt": 0.0125,
        "news_events_untrusted": [],
    }
    buy = {"action": "BUY", "symbol": SYM, "reason": "x", "confidence": 0.8}
    for state in (broker.TRADABILITY_HALTED, broker.TRADABILITY_UNKNOWN):
        out = safety.enforce(
            buy, ctx, cfg,
            tradability_fn=lambda _, s=state: (s, "reason"))
        assert out["vetoed"] is True and out["final_action"] == "REJECT"


def test_safety_allows_sell_when_tradability_unknown():
    cfg = {"trading_enabled": True, "horizon_sessions": 3,
           "sleeve": 0.25, "cost_rt": 0.0125}
    ctx = {
        "trading_enabled": True, "horizon_sessions": 3,
        "cadence": {"may_decide": False, "reason": "exits not gated"},
        "flat": False,
        "open_position": {"symbol": SYM, "held_sessions": 3,
                          "entry_price": 100.0},
        "candidates": [], "threshold": 0.90, "sleeve": 0.25,
        "cost_rt": 0.0125, "news_events_untrusted": [],
    }
    sell = {"action": "SELL", "symbol": SYM, "reason": "exit",
            "confidence": 0.8}
    out = safety.enforce(sell, ctx, cfg, halted_fn=lambda _: (False, ""),
                         tradability_fn=lambda _: (
                             broker.TRADABILITY_UNKNOWN, "unverified"))
    assert out["vetoed"] is False and out["final_action"] == "SELL"


def test_broker_buy_no_fill_for_halted_and_unknown(tmp_path):
    session = _current_session(tmp_path)
    for state, expected in (("ممنوع-متوقف", "NO_FILL_HALTED"),
                            ("وضعیت جدید", "NO_FILL_UNVERIFIED")):
        path = _seed(tmp_path / expected, state=state, d_even=session)
        with db.connect(path) as con:
            order = broker.buy(con, SYM, 100.0, 0.3, None, "x")
        assert order["status"] == expected


def test_broker_sell_halted_blocked_unknown_exit_explicit(tmp_path):
    session = _current_session(tmp_path)
    path = _seed(tmp_path / "halted", state="ممنوع-متوقف", d_even=session)
    with db.session(path) as con:
        con.execute("INSERT INTO positions (symbol,entry_price,qty,entry_cost)"
                    " VALUES (?,?,?,?)", (SYM, 100.0, 10, 0.5))
    with db.connect(path) as con:
        order = broker.sell(con, SYM, 110.0, None, "exit")
    assert order["status"] == "NO_FILL_HALTED"

    path = _seed(tmp_path / "unknown", state="وضعیت جدید", d_even=session)
    with db.session(path) as con:
        con.execute("INSERT INTO positions (symbol,entry_price,qty,entry_cost)"
                    " VALUES (?,?,?,?)", (SYM, 100.0, 10, 0.5))
    with db.connect(path) as con:
        order = broker.sell(con, SYM, 110.0, None, "exit")
    assert order["status"] == "FILLED"
    assert "tradability unverified" in order["note"]


def test_api_product_and_advisor_agree_on_halted_state(tmp_path, monkeypatch):
    session = _current_session(tmp_path)
    path = _seed(tmp_path, state="ممنوع-متوقف", d_even=session)
    real_connect = db.connect
    monkeypatch.setattr(api.db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(api, "_score_map", dict)
    rows = api.symbol_list()
    row = next(r for r in rows if r["symbol"] == SYM)
    assert row["tradability"] == broker.TRADABILITY_HALTED
    assert row["halted"] is True

    with real_connect(path) as con:
        p = next(r for r in product.light_symbols(con) if r["symbol"] == SYM)
        halted, _ = advisor._halted_state(con, SYM, session)
    assert p["tradability"] == broker.TRADABILITY_HALTED
    assert p["halted"] is True
    assert halted is True
