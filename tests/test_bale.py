"""Offline tests for Bale Messenger bot (Polling mode + multi-user isolation)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from live import alert_studio as studio
from live import api, api_features as AF, auth, bale, db, news_impact as NI, user_store


def _make_client(updates: list[dict] | None = None):
    sent: list[dict] = []

    def client(method: str, api_method: str, *, params=None, payload=None,
               timeout: float = 15.0) -> dict:
        if api_method == "getUpdates":
            offset = int((params or {}).get("offset") or 0)
            res = [u for u in (updates or []) if int(u.get("update_id", -1)) >= offset]
            return {"ok": True, "result": res}
        if api_method == "sendMessage":
            sent.append(dict(payload or {}))
            return {"ok": True, "result": {"message_id": len(sent)}}
        raise AssertionError(f"unexpected Bale API method: {api_method}")

    return client, sent


def test_dormant_when_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("BALE_BOT_TOKEN", raising=False)
    monkeypatch.delenv("BALE_BOT_USERNAME", raising=False)
    sp = tmp_path / "bale.json"

    st = bale.status("local", state_path=sp)
    assert st["ok"] is True and st["configured"] is False and st["connected"] is False

    assert bale.poll_once(state_path=sp)["skipped"] is True
    assert bale.evaluate_and_dispatch(state_path=sp)["skipped"] is True
    test_res = bale.send_test("local", state_path=sp)
    assert test_res["ok"] is False and "BALE_BOT_TOKEN" in test_res["error"]


def test_link_poll_start_status_and_stop_single_user(tmp_path, monkeypatch):
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:test")
    monkeypatch.setenv("BALE_BOT_USERNAME", "@hamrah_tse_bot")
    sp = tmp_path / "bale.json"
    udb = tmp_path / "users.db"

    link = bale.create_link("local", state_path=sp)
    assert link["ok"] is True and link["configured"] is True
    assert link["bot_username"] == "hamrah_tse_bot"
    assert link["deep_link"] == f"https://ble.ir/hamrah_tse_bot?start={link['code']}"
    assert link["manual_command"] == f"/start {link['code']}"

    updates = [
        {
            "update_id": 10,
            "message": {
                "chat": {"id": 99001},
                "from": {"username": "ali_trader", "first_name": "علی"},
                "text": f"/start {link['code']}",
            },
        },
        # Reusing the same one-time code must be rejected.
        {
            "update_id": 11,
            "message": {
                "chat": {"id": 99002},
                "from": {"username": "intruder"},
                "text": f"/start {link['code']}",
            },
        },
        {
            "update_id": 12,
            "message": {"chat": {"id": 99001}, "text": "/status"},
        },
    ]
    client, sent = _make_client(updates)
    out = bale.poll_once(client=client, state_path=sp, users_db_path=udb)
    assert out["ok"] is True and out["updates"] == 3 and out["offset"] == 13

    st = bale.status("local", state_path=sp, users_db_path=udb)
    assert st["connected"] is True
    assert st["bale_username"] == "ali_trader"
    assert st["first_name"] == "علی"
    assert st["pending_code"] == ""

    assert len(sent) == 3
    assert sent[0]["chat_id"] == 99001 and "برقرار شد" in sent[0]["text"]
    assert sent[1]["chat_id"] == 99002 and "نامعتبر" in sent[1]["text"]
    assert sent[2]["chat_id"] == 99001 and "متصل" in sent[2]["text"]

    # Test /stop disconnects cleanly.
    c2, s2 = _make_client([{
        "update_id": 13,
        "message": {"chat": {"id": 99001}, "text": "/stop"},
    }])
    bale.poll_once(client=c2, state_path=sp, users_db_path=udb)
    assert bale.status("local", state_path=sp, users_db_path=udb)["connected"] is False
    assert "قطع شد" in s2[0]["text"]


def test_expired_link_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:test")
    sp = tmp_path / "bale.json"
    udb = tmp_path / "users.db"

    link = bale.create_link("local", state_path=sp)
    st = bale.load_state(sp)
    st["pending_links"][link["code"]]["expires_at"] = time.time() - 5
    bale.save_state(st, sp)

    client, sent = _make_client([{
        "update_id": 1,
        "message": {"chat": {"id": 777}, "text": f"/start {link['code']}"},
    }])
    bale.poll_once(client=client, state_path=sp, users_db_path=udb)
    assert bale.status("local", state_path=sp, users_db_path=udb)["connected"] is False
    assert "نامعتبر یا منقضی" in sent[0]["text"]


def test_multi_user_isolation_for_bale(tmp_path, monkeypatch):
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:test")
    sp = tmp_path / "bale.json"
    udb = tmp_path / "users.db"
    u1 = user_store.create_user("reza", "pass12345678", path=udb)["id"]
    u2 = user_store.create_user("sara", "pass12345678", path=udb)["id"]

    l1 = bale.create_link(u1, state_path=sp)
    client, sent = _make_client([{
        "update_id": 5,
        "message": {"chat": {"id": 5001}, "from": {"username": "reza_b"},
                    "text": f"/start {l1['code']}"},
    }])
    bale.poll_once(client=client, state_path=sp, users_db_path=udb)

    s1 = bale.status(u1, state_path=sp, users_db_path=udb)
    s2 = bale.status(u2, state_path=sp, users_db_path=udb)
    s_loc = bale.status("local", state_path=sp, users_db_path=udb)
    assert s1["connected"] is True and s1["bale_username"] == "reza_b"
    assert s2["connected"] is False and s_loc["connected"] is False
    assert [uid for uid, _ in bale.all_connected_users(state_path=sp, users_db_path=udb)] == [u1]
    assert bale.send_test(u1, client=client, state_path=sp, users_db_path=udb)["ok"] is True
    assert bale.send_test(u2, client=client, state_path=sp, users_db_path=udb)["ok"] is False


def test_evaluate_and_dispatch_alerts_and_watchlist_news_with_dedup(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:test")
    sp = tmp_path / "bale.json"
    udb = tmp_path / "users.db"
    monkeypatch.setattr(bale, "STATE_PATH", sp)
    monkeypatch.setattr(user_store, "USERS_DB_PATH", udb)

    # Isolate local config files in tmp_path
    monkeypatch.setattr(AF, "WATCHLIST_PATH", tmp_path / "watchlist.json")
    monkeypatch.setattr(AF, "ALERT_RULES_PATH", tmp_path / "alert_rules.json")
    monkeypatch.setattr(AF, "ALERT_LOG_PATH", tmp_path / "alert_log.json")
    monkeypatch.setattr(AF, "ALERT_STUDIO_PATH", tmp_path / "alert_studio.json")

    # Connect local user
    bale.save_user_state("local", {
        "chat_id": 4242, "bale_username": "tester", "first_name": "T",
        "connected_at": "2026-12-15T10:00:00",
        "prefs": {"studio_alerts": True, "simple_alerts": True, "watchlist_news": True},
        "sent_news_keys": [],
    }, state_path=sp)

    # 1. Watchlist + news impact DB
    AF._write_json(AF.WATCHLIST_PATH, {"symbols": ["فولاد"]})
    db_path = tmp_path / "paper.db"
    db.init(db_path)
    con = db.connect(db_path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) VALUES (?,?,?,?)",
                ("irna", "n1", "خبر\u200cفوری درباره فولاد", "2026-12-15T12:00:00"))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "n1", "فولاد", "model", "positive", 0.7, 0.8,
         "افزایش\u200cصادرات", "تحلیل کامل", "test"))
    con.commit()
    con.close()

    # 2. One studio rule + mock snapshots
    compiled = studio.fallback_parse("اگر قیمت فولاد بالای 5000 رفت خبرم کن", ["فولاد"])
    st_data = studio.load(AF.ALERT_STUDIO_PATH)
    st_data, _ = studio.add_rule(st_data, compiled["rule"], user_id="local",
                                 universe=["فولاد"])
    studio.save(st_data, AF.ALERT_STUDIO_PATH)

    monkeypatch.setattr(
        AF, "_studio_snapshots",
        lambda syms, uid="local": ({"فولاد": {"symbol": "فولاد", "close": 5500.0}}, []),
    )
    monkeypatch.setattr(
        AF.screener_mod, "build",
        lambda syms: ([{"symbol": "فولاد", "close": 5500.0,
                        "drawdown": -0.02, "flat_share20": 0.0}], []),
    )

    # 3. One simple price rule
    AF._write_json(AF.ALERT_RULES_PATH, {"rules": [{
        "symbol": "فولاد", "kind": "price_above", "value": 5200.0,
        "note": "مقاومت", "cooldown_min": 60, "enabled": True,
    }]})

    client, sent = _make_client()
    r1 = bale.evaluate_and_dispatch(
        client=client, state_path=sp, users_db_path=udb, db_path=db_path)
    assert r1["ok"] is True and r1["sent"] == 3
    texts = "\n".join(m["text"] for m in sent)
    assert "فولاد" in texts
    assert "افزایش صادرات" in texts
    assert "\u200c" not in sent[2]["text"]

    # Second run immediately afterwards must send 0 messages (cooldown + sent_news_keys).
    r2 = bale.evaluate_and_dispatch(
        client=client, state_path=sp, users_db_path=udb, db_path=db_path)
    assert r2["sent"] == 0


def test_bale_http_routes_and_ui_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:test")
    monkeypatch.setenv("BALE_BOT_USERNAME", "hamrah_tse_bot")
    monkeypatch.setattr(bale, "STATE_PATH", tmp_path / "bale.json")
    monkeypatch.setattr(auth, "ENABLED", False)

    client = TestClient(api.app)
    st = client.get("/api/bale/status").json()
    assert st["ok"] and st["configured"] is True and st["connected"] is False

    lk = client.post("/api/bale/link").json()
    assert lk["ok"] and lk["deep_link"].startswith("https://ble.ir/hamrah_tse_bot?start=")

    pr = client.post("/api/bale/prefs", json={"watchlist_news": False}).json()
    assert pr["prefs"]["watchlist_news"] is False and pr["prefs"]["studio_alerts"] is True

    # Test fails cleanly with 422 when user hasn't clicked Start in Bale yet
    assert client.post("/api/bale/test").status_code == 422
    assert client.post("/api/bale/disconnect").status_code == 200

    root = Path(__file__).resolve().parent.parent
    html = (root / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "live" / "static" / "app.js").read_text(encoding="utf-8")
    for elem_id in ("bale-card", "bale-badge", "bale-link-btn", "bale-test-btn",
                    "bale-disconnect-btn", "bale-pref-studio", "bale-pref-simple",
                    "bale-pref-news"):
        assert f'id="{elem_id}"' in html
    assert "/api/bale/status" in js
    assert "/api/bale/link" in js
