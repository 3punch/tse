"""Offline unit & API tests for all 10 advanced labs & decision tools."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from live import (
    api,
    auth,
    behavioral_coach,
    codal_detective,
    data_copilot,
    db,
    debate,
    knowledge_graph,
    macro_regime,
    orderbook_recorder,
    radar,
    telegram,
    time_machine,
    user_store,
)
from live import news_impact as NI


def _seed_5m_parquet(bars_dir: Path, symbol: str = "فولاد", days: int = 3) -> None:
    bars_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    base_px = 5000.0
    for d in range(days):
        day = (datetime(2026, 11, 1) + timedelta(days=d)).date()
        for bar_i in range(18):
            ts = datetime.combine(day, datetime.min.time()) + timedelta(hours=9, minutes=bar_i * 5)
            px = base_px + d * 200 + bar_i * 15
            rows.append({
                "ts": ts,
                "open": px - 5,
                "high": px + 10,
                "low": px - 10,
                "close": px,
                "volume": 100_000 + bar_i * 10_000,
            })
    pd.DataFrame(rows).to_parquet(bars_dir / f"{symbol}.parquet", index=False)


def _seed_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "paper.db"
    db.init(db_path)
    con = db.connect(db_path)
    NI.init(con)
    con.execute("INSERT INTO instruments(ins_code, symbol, name) VALUES ('1', 'فولاد', 'فولاد مبارکه')")
    con.execute("INSERT INTO instruments(ins_code, symbol, name) VALUES ('2', 'خودرو', 'ایران خودرو')")
    # 30 daily bars
    base = datetime(2026, 10, 1)
    for i in range(30):
        d = int((base + timedelta(days=i)).strftime("%Y%m%d"))
        px_f = 5000.0 * (1.0 + 0.01 * i)
        px_k = 1000.0 * (1.0 + 0.005 * (i % 7 - 3))
        vol_f = 1_000_000.0 if i < 29 else 9_500_000.0  # volume spike on last day
        con.execute(
            "INSERT INTO bars_daily(ins_code,d_even,open,high,low,close,ref,last_price,volume,value,trade_count)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("1", d, px_f - 10, px_f + 20, px_f - 20, px_f, px_f - 30, px_f, vol_f, vol_f * px_f, 500),
        )
        con.execute(
            "INSERT INTO bars_daily(ins_code,d_even,open,high,low,close,ref,last_price,volume,value,trade_count)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("2", d, px_k, px_k + 5, px_k - 5, px_k, px_k - 10, px_k, 800_000, 800_000 * px_k, 300),
        )
    # News raw + impacts (including hype + political keywords)
    for idx in range(1, 6):
        dt = f"2026-10-{10+idx:02d}T10:00:00"
        con.execute(
            "INSERT INTO news_raw(channel,message_id,posted_at,text,views) VALUES (?,?,?,?,?)",
            ("ch", f"m{idx}", dt, f"فولاد صف خرید و پرواز با تحریم و مذاکره {idx}", 5000),
        )
        con.execute(
            "INSERT INTO news_symbols(channel,message_id,symbol,source,confidence,impact) VALUES (?,?,?,?,?,?)",
            ("ch", f"m{idx}", "فولاد", "model", 0.8, "negative" if idx % 2 == 0 else "positive"),
        )
        con.execute(
            "INSERT INTO news_impact(channel,message_id,symbol,source,direction,magnitude,confidence,reason,analysis,model)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("ch", f"m{idx}", "فولاد", "model", "negative" if idx % 2 == 0 else "positive",
             0.6, 0.75, "تحولات صادراتی و ارز", "تحلیل کامل", "test"),
        )
    con.commit()
    con.close()
    return db_path


def test_time_machine_replay_challenge_and_isolation(tmp_path):
    bdir = tmp_path / "bars"
    _seed_5m_parquet(bdir, "فولاد", days=2)
    db_path = _seed_db(tmp_path)
    udb = tmp_path / "users.db"
    u1 = user_store.create_user("uone", "pass1234", path=udb)["id"]
    u2 = user_store.create_user("utwo", "pass1234", path=udb)["id"]

    sess = time_machine.start_session(
        u1, challenge=True, bars_dir=bdir, db_path=db_path, users_db_path=udb, rng_seed=7)
    assert sess["challenge"] is True and sess["revealed"] is False
    assert "پنهان" in sess["display_date"] and sess["display_symbol"].startswith("چالش")

    s2 = time_machine.step_session(u1, sess["id"], steps=4, bars_dir=bdir, db_path=db_path, users_db_path=udb)
    assert s2["cursor"] == 6

    s3 = time_machine.trade_in_session(u1, sess["id"], side="buy", fraction=0.5,
                                       bars_dir=bdir, db_path=db_path, users_db_path=udb)
    assert s3["paper"]["qty"] > 0 and len(s3["trades"]) == 1

    # Other user cannot access u1's replay session
    try:
        time_machine.step_session(u2, sess["id"], steps=1, bars_dir=bdir, db_path=db_path, users_db_path=udb)
        raise AssertionError("expected TimeMachineError for cross-user session")
    except time_machine.TimeMachineError:
        pass

    rev = time_machine.reveal_session(u1, sess["id"], bars_dir=bdir, db_path=db_path, users_db_path=udb)
    assert rev["revealed"] is True and rev["scorecard"]["real_symbol"] == "فولاد"


def test_knowledge_graph_multi_hop_propagation():
    g = knowledge_graph.build_graph()
    assert len(g["nodes"]) >= 30 and len(g["edges"]) >= 30

    # Gas shock -> پارس / فارس (negative) -> شستا (2nd hop) -> لوتوس (3rd hop)
    res = knowledge_graph.propagate_news("قطعی گاز پتروشیمی ها", source_node="گاز_خوراک", max_hops=3)
    by_node = {x["node"]: x for x in res["impacts"]}
    assert by_node["پارس"]["hop"] == 1 and by_node["پارس"]["direction"] == "negative"
    assert by_node["فارس"]["direction"] == "negative"
    assert by_node["شستا"]["hop"] >= 2 and by_node["لوتوس"]["hop"] == 3

    # Steel price up -> negative cost pressure on خودرو
    res_steel = knowledge_graph.propagate_news("افزایش قیمت ورق فولاد", source_node="فولاد", direction="positive")
    by_steel = {x["node"]: x for x in res_steel["impacts"]}
    assert by_steel["خودرو"]["direction"] == "negative"


def test_codal_detective_text_and_scan():
    txt = """
    گزارش تفسیری و صورت مالی - اظهارنظر مشروط حسابرس
    اصلاحیه پیش بینی سود
    درآمد عملیاتی: 2500000
    جریان نقد عملیاتی: -120000
    سود هر سهم: 400
    """
    out = codal_detective.analyze_filing_text(txt, symbol="فولاد", prev_eps=250)
    assert out["ok"] is True and out["anomaly_score"] >= 50
    codes = {f["code"] for f in out["flags"]}
    assert {"auditor_qualified", "amendment", "sales_vs_negative_cashflow", "eps_surprise"} <= codes

    scan = codal_detective.scan_codal_anomalies(
        ["فولاد"],
        codal_items=[
            {"symbol": "فولاد", "title": "اصلاحیه اول پیش بینی", "jalali_date": "1405/09/20"},
            {"symbol": "فولاد", "title": "اصلاحیه دوم شفاف سازی", "jalali_date": "1405/09/22"},
        ],
        fundamentals_items=[{"symbol": "فولاد", "pe": 18.0, "sector_median_pe": 7.0, "eps": 400}],
    )
    assert scan["items"][0]["symbol"] == "فولاد"
    assert scan["items"][0]["amendment_count"] == 2
    assert scan["items"][0]["anomaly_score"] >= 50


def test_orderbook_recorder_radar_and_bookmap(tmp_path):
    from datetime import datetime, timedelta, timezone

    db_path = _seed_db(tmp_path)
    # Use current dates: the recorder prunes snapshots older than 30 days.
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    con = db.connect(db_path)
    # Record 2 snapshots showing a large bid wall vanishing (>70% drop)
    orderbook_recorder.record_snapshot(
        con, "فولاد",
        {"available": True, "queue": "صف خرید", "queue_volume": 1_000_000,
         "bids": [{"price": 5500, "volume": 1_000_000}], "asks": [{"price": 5550, "volume": 20_000}]},
        last_price=5500, collected_at=day + "T10:00:00",
    )
    orderbook_recorder.record_snapshot(
        con, "فولاد",
        {"available": True, "queue": None, "queue_volume": 0,
         "bids": [{"price": 5500, "volume": 100_000}], "asks": [{"price": 5550, "volume": 25_000}]},
        last_price=5510, collected_at=day + "T10:02:00",
    )
    con.close()

    bm = radar.bookmap_heatmap("فولاد", db_path=db_path)
    assert bm["snapshots"] == 2 and len(bm["cells"]) == 4
    assert len(bm["wall_pulls"]) == 1 and bm["wall_pulls"][0]["drop_pct"] == 90.0

    rad = radar.scan_excitement_radar(["فولاد", "خودرو"], db_path=db_path)
    assert rad["items"][0]["symbol"] == "فولاد"
    assert rad["items"][0]["excitement_risk"] >= 40


def test_debate_premortem_and_behavioral_coach(tmp_path):
    db_path = _seed_db(tmp_path)
    deb = debate.build_debate("فولاد", use_llm=False, db_path=db_path)
    assert deb["ok"] and len(deb["bull_agent"]["points"]) >= 1 and len(deb["bear_agent"]["points"]) >= 1

    pm = debate.premortem("فولاد", action="buy_paper", reason="کوتاه", db_path=db_path)
    assert pm["ok"] and len(pm["scenarios"]) >= 2

    entries = [
        {"symbol": "فولاد", "status": "resolved", "return_pct": 6.0, "mfe_pct": 12.0,
         "discipline_tag": "early_exit", "condition_broken": False, "decided_at": "2026-10-12T10:00:00",
         "snapshot": {"atr_pct": 0.02}},
        {"symbol": "فولاد", "status": "resolved", "return_pct": -9.0, "mfe_pct": 1.0,
         "discipline_tag": "fomo", "condition_broken": True, "decided_at": "2026-10-12T11:00:00",
         "snapshot": {"atr_pct": 0.05}},
        {"symbol": "فولاد", "status": "resolved", "return_pct": 4.0, "mfe_pct": 5.0,
         "discipline_tag": "planned", "condition_broken": False, "created_at": "2026-10-18T10:00:00",
         "snapshot": {"atr_pct": 0.02}},
    ]
    coach = behavioral_coach.analyze_behavior(entries, db_path=db_path)
    assert coach["ok"] and coach["ghost_trades"]["discipline_gap_pct"] > 0
    assert coach["ghost_trades"]["disciplined_total_pct"] > coach["ghost_trades"]["real_total_pct"]
    # journal rows carry decided_at (one legacy-shaped row falls back to
    # created_at); the ghost curve dates must come from the real field
    dates = [c["date"] for c in coach["ghost_trades"]["curve"]]
    assert dates == ["2026-10-12", "2026-10-12", "2026-10-18"]


def test_behavioral_coach_ghost_does_not_invent_an_mfe_capture(tmp_path):
    """The disciplined ghost may skip impulsive entries; it may NOT claim
    75% of the best excursion (MFE) on an early exit that never happened.
    A real -2% with MFE +20% stays -2% for the ghost too."""
    db_path = _seed_db(tmp_path)
    entries = [
        {"symbol": "فولاد", "status": "resolved", "return_pct": -2.0, "mfe_pct": 20.0,
         "discipline_tag": "early_exit", "condition_broken": False,
         "decided_at": "2026-10-12T10:00:00", "snapshot": {"atr_pct": 0.02}},
        {"symbol": "فولاد", "status": "resolved", "return_pct": 1.0, "mfe_pct": 3.0,
         "discipline_tag": "planned", "condition_broken": False,
         "decided_at": "2026-10-13T10:00:00", "snapshot": {"atr_pct": 0.02}},
    ]
    coach = behavioral_coach.analyze_behavior(entries, db_path=db_path)
    curve = coach["ghost_trades"]["curve"]
    assert curve[0]["ghost_ret"] == -2.0, "no invented MFE capture"
    assert coach["ghost_trades"]["discipline_gap_pct"] == 0.0
    assert "MFE" in coach["ghost_method"]


def test_macro_simulator_political_risk_and_regime(tmp_path):
    db_path = _seed_db(tmp_path)
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    dates = [(datetime(2026, 10, 1) + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(30)]
    pd.DataFrame({"date": dates, "close": np.linspace(60000, 68000, 30)}).to_csv(raw_dir / "usd_daily.csv", index=False)
    pd.DataFrame({"date": dates, "close": np.linspace(45000000, 52000000, 30)}).to_csv(raw_dir / "gold_daily.csv", index=False)

    pol = macro_regime.political_risk_index(db_path=db_path)
    assert pol["ok"] and pol["current_index"] > 0

    reg = macro_regime.detect_market_regime(db_path=db_path)
    assert reg["ok"] and reg["current"]["regime"] in ("stagnation", "bull_balanced", "euphoria", "panic")

    sim = macro_regime.simulate_macro_scenario(
        usd_pct=15, gold_pct=10, index_pct=5, political_shock=5,
        symbols=["فولاد", "خودرو"], db_path=db_path, raw_dir=raw_dir,
    )
    assert sim["ok"] and len(sim["symbols"]) == 2
    for row in sim["symbols"]:
        assert row["p10"] <= row["p50"] <= row["p90"]


def test_data_copilot_and_messenger_bot_integration(tmp_path, monkeypatch):
    db_path = _seed_db(tmp_path)
    res = data_copilot.answer("کدام نماد ها ۳ روز پیاپی ورود پول و خبر منفی داشتند؟", db_path=db_path)
    assert res["ok"] and res["tool"] == "inflow_and_news"
    assert any(r[0] == "فولاد" for r in res["rows"])

    # Also test Telegram bot interactive /quote & /watch via poll_once
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    sp = tmp_path / "tg.json"
    udb = tmp_path / "users.db"
    telegram.save_user_state("local", {"chat_id": 555, "prefs": {"studio_alerts": True, "simple_alerts": True, "watchlist_news": True}}, state_path=sp)

    sent = []

    def fake_client(method, api_method, *, params=None, payload=None, timeout=15.0):
        if api_method == "getUpdates":
            off = int((params or {}).get("offset") or 0)
            ups = [
                {"update_id": 1, "message": {"chat": {"id": 555}, "text": "/watch فولاد"}},
                {"update_id": 2, "message": {"chat": {"id": 555}, "text": "/quote فولاد"}},
            ]
            return {"ok": True, "result": [u for u in ups if u["update_id"] >= off]}
        sent.append(payload)
        return {"ok": True, "result": {"message_id": len(sent)}}

    from live import api_features as AF
    real_connect = db.connect
    monkeypatch.setattr(AF, "WATCHLIST_PATH", tmp_path / "watchlist.json")
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(p or db_path))
    telegram.poll_once(client=fake_client, state_path=sp, users_db_path=udb)
    assert len(sent) == 2
    assert "واچ لیست اضافه شد" in sent[0]["text"]
    assert "فولاد" in sent[1]["text"]


def test_labs_http_routes_and_ui_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", False)
    db_path = _seed_db(tmp_path)
    bdir = tmp_path / "bars"
    _seed_5m_parquet(bdir, "فولاد", days=2)

    real_connect = db.connect
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(p or db_path))
    monkeypatch.setattr(time_machine.cfg, "BARS_DIR", bdir)
    monkeypatch.setattr(time_machine, "TM_STATE_PATH", tmp_path / "tm.json")

    client = TestClient(api.app)
    assert client.get("/api/graph/overview").status_code == 200
    assert client.post("/api/graph/propagate", json={"source_node": "گاز_خوراک"}).status_code == 200
    assert client.get("/api/codal/detective").status_code == 200
    assert client.post("/api/codal/detective/analyze", json={"text": "اصلاحیه فروش"}).status_code == 200
    assert client.get("/api/radar/excitement").status_code == 200
    assert client.get("/api/radar/bookmap/فولاد").status_code == 200
    assert client.get("/api/debate/فولاد").status_code == 200
    assert client.post("/api/journal/premortem", json={"symbol": "فولاد", "reason": "تست"}).status_code == 200
    assert client.get("/api/macro/political-risk").status_code == 200
    assert client.get("/api/macro/regime").status_code == 200
    assert client.post("/api/macro/simulate", json={"usd_pct": 10, "symbols": ["فولاد"]}).status_code == 200
    assert client.get("/api/journal/coach").status_code == 200
    assert client.post("/api/copilot/ask", json={"question": "فاز بازار چیه؟"}).status_code == 200
    assert client.get("/api/time-machine/sessions/فولاد").status_code == 200
    r_tm = client.post("/api/time-machine/start", json={"symbol": "فولاد"})
    assert r_tm.status_code == 200
    sid = r_tm.json()["session"]["id"]
    assert client.post("/api/time-machine/step", json={"session_id": sid, "steps": 2}).status_code == 200
    assert client.post("/api/time-machine/trade", json={"session_id": sid, "side": "buy", "fraction": 0.5}).status_code == 200
    assert client.post("/api/time-machine/reveal", json={"session_id": sid}).status_code == 200
    assert client.get("/api/time-machine/sessions").status_code == 200
    assert client.post("/api/time-machine/delete", json={"session_id": sid}).status_code == 200

    root = Path(__file__).resolve().parent.parent
    html = (root / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "live" / "static" / "app.js").read_text(encoding="utf-8")
    # tm-card left the journal page with the decision-journal rewrite; the
    # time-machine backend routes above are still exercised via the client.
    for elem_id in ("coach-card", "radar-card", "macro-card",
                    "graph-card", "codal-detective-card", "debate-card",
                    "copilot-card", "journal-premortem-btn"):
        assert f'id="{elem_id}"' in html
    assert "tm-card" not in html.split('id="section-journal"')[1].split('id="section-notes"')[0]
    assert "/api/copilot/ask" in js
    assert "/api/copilot/ask" in js


def test_labs_pydantic_validation_and_rate_limiting(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", False)
    auth.reset_rate_limits()
    db_path = _seed_db(tmp_path)
    real_connect = db.connect
    monkeypatch.setattr(db, "DB_PATH", db_path)
    monkeypatch.setattr(db, "connect", lambda p=None: real_connect(p or db_path))

    client = TestClient(api.app)

    # Invalid inputs must return 422 cleanly (never 500)
    assert client.post("/api/macro/simulate", json={"usd_pct": "abc"}).status_code == 422
    assert client.post("/api/macro/simulate", json={"n_sims": 99999}).status_code == 422
    assert client.post("/api/time-machine/step", json={"session_id": "x", "steps": "abc"}).status_code == 422
    assert client.post("/api/time-machine/trade", json={"session_id": "x", "side": "hack"}).status_code == 422
    assert client.post("/api/copilot/ask", json={"question": "   "}).status_code == 422
    assert client.post("/api/journal/premortem", json={"symbol": "   "}).status_code == 422
    assert client.get("/api/macro/political-risk?days=9999").status_code == 422

    # Rate limit enforcement on copilot & macro simulator (429 after quota)
    auth.reset_rate_limits()
    for _ in range(30):
        assert client.post("/api/copilot/ask", json={"question": "فاز بازار چیه؟"}).status_code == 200
    assert client.post("/api/copilot/ask", json={"question": "فاز بازار چیه؟"}).status_code == 429

    auth.reset_rate_limits()
    for _ in range(20):
        assert client.post("/api/macro/simulate", json={"usd_pct": 5, "symbols": ["فولاد"]}).status_code == 200
    assert client.post("/api/macro/simulate", json={"usd_pct": 5, "symbols": ["فولاد"]}).status_code == 429
    auth.reset_rate_limits()


def test_premortem_user_isolation_and_retention_pruning(tmp_path, monkeypatch):
    from datetime import UTC

    from live import api_features as AF

    # 1. Orderbook 30-day retention pruning
    db_path = _seed_db(tmp_path)
    con = db.connect(db_path)
    book = {"available": True, "bids": [{"price": 5000, "volume": 100}], "asks": []}
    orderbook_recorder.record_snapshot(con, "فولاد", book, collected_at="2026-09-01T10:00:00")
    orderbook_recorder.record_snapshot(con, "فولاد", book, collected_at="2026-10-30T10:00:00")
    deleted = orderbook_recorder.prune_old_snapshots(
        con, keep_days=30, now=datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
    )
    assert deleted == 1
    assert len(orderbook_recorder.snapshots_for(con, "فولاد")) == 1
    con.close()

    # 2. Time Machine session cap & TTL pruning
    bdir = tmp_path / "bars"
    _seed_5m_parquet(bdir, "فولاد", days=2)
    tm_path = tmp_path / "tm.json"
    for _ in range(time_machine.MAX_SESSIONS_PER_USER + 4):
        time_machine.start_session("local", symbol="فولاد", bars_dir=bdir, db_path=db_path, state_path=tm_path)
    assert len(time_machine.list_user_sessions("local", state_path=tm_path)) == time_machine.MAX_SESSIONS_PER_USER

    # 3. Pre-mortem user isolation (reads only caller's journal & is read-only)
    udb = tmp_path / "users.db"
    monkeypatch.setattr(user_store, "USERS_DB_PATH", udb)
    u1 = user_store.create_user("alice", "pass1234", path=udb)
    u2 = user_store.create_user("bob", "pass1234", path=udb)
    monkeypatch.setattr(auth, "ENABLED", True)
    monkeypatch.setattr(auth, "MULTI_USER", True)
    monkeypatch.setattr(AF, "_jrn_load", lambda uid: {
        "entries": [{"symbol": "فولاد", "status": "resolved", "return_pct": -8.0, "discipline_tag": "fomo"}]
    } if uid == u1["id"] else {"entries": []})

    client = TestClient(api.app)
    t1 = auth.make_token(u1["id"], u1["username"])
    t2 = auth.make_token(u2["id"], u2["username"])

    r1 = client.post("/api/journal/premortem", json={"symbol": "فولاد", "reason": "تست شخصی"},
                     cookies={auth.COOKIE: t1}).json()
    r2 = client.post("/api/journal/premortem", json={"symbol": "فولاد", "reason": "تست شخصی"},
                     cookies={auth.COOKIE: t2}).json()
    assert r1["persisted"] is False and r2["persisted"] is False
    assert any(s["source"] == "ژورنال شخصی کاربر" for s in r1["scenarios"])
    assert not any(s["source"] == "ژورنال شخصی کاربر" for s in r2["scenarios"])


def test_colab_eval_dataset_and_baselines():
    import json

    root = Path(__file__).resolve().parent.parent
    rows = json.loads((root / "colab" / "eval_headlines.json").read_text(encoding="utf-8"))
    nb = (root / "colab" / "news_analysis_eval.ipynb").read_text(encoding="utf-8")
    assert len(rows) >= 200
    assert "همیشه مثبت" in nb and "کلاس غالب" in nb

