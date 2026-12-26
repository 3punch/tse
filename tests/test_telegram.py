"""Offline tests for Telegram Messenger bot (Polling + proxy/custom base + multi-user)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from live import alert_studio as studio
from live import api, api_features as AF, auth, bale, db, news_impact as NI, telegram, user_store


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
        raise AssertionError(f"unexpected Telegram API method: {api_method}")

    return client, sent


def test_dormant_when_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_USERNAME", raising=False)
    sp = tmp_path / "telegram.json"

    st = telegram.status("local", state_path=sp)
    assert st["ok"] is True and st["configured"] is False and st["connected"] is False

    assert telegram.poll_once(state_path=sp)["skipped"] is True
    assert telegram.evaluate_and_dispatch(state_path=sp)["skipped"] is True
    test_res = telegram.send_test("local", state_path=sp)
    assert test_res["ok"] is False and "TELEGRAM_BOT_TOKEN" in test_res["error"]


def test_link_poll_start_status_and_stop_single_user(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "@hamrah_tg_bot")
    sp = tmp_path / "telegram.json"
    udb = tmp_path / "users.db"

    link = telegram.create_link("local", state_path=sp)
    assert link["ok"] is True and link["configured"] is True
    assert link["bot_username"] == "hamrah_tg_bot"
    assert link["deep_link"] == f"https://t.me/hamrah_tg_bot?start={link['code']}"
    assert link["manual_command"] == f"/start {link['code']}"

    updates = [
        {
            "update_id": 20,
            "message": {
                "chat": {"id": 88001},
                "from": {"username": "mina_tg", "first_name": "مینا"},
                "text": f"/start {link['code']}",
            },
        },
        # Reusing the same one-time code must be rejected.
        {
            "update_id": 21,
            "message": {
                "chat": {"id": 88002},
                "from": {"username": "intruder"},
                "text": f"/start {link['code']}",
            },
        },
        {
            "update_id": 22,
            "message": {"chat": {"id": 88001}, "text": "/status"},
        },
    ]
    client, sent = _make_client(updates)
    out = telegram.poll_once(client=client, state_path=sp, users_db_path=udb)
    assert out["ok"] is True and out["updates"] == 3 and out["offset"] == 23

    st = telegram.status("local", state_path=sp, users_db_path=udb)
    assert st["connected"] is True
    assert st["telegram_username"] == "mina_tg"
    assert st["first_name"] == "مینا"
    assert st["pending_code"] == ""

    assert len(sent) == 3
    assert sent[0]["chat_id"] == 88001 and "برقرار شد" in sent[0]["text"]
    assert "/status" in sent[0]["text"] and "/stop" in sent[0]["text"]
    assert sent[1]["chat_id"] == 88002 and "نامعتبر" in sent[1]["text"]
    assert sent[2]["chat_id"] == 88001 and "متصل" in sent[2]["text"]

    # /stop disconnects cleanly
    c2, s2 = _make_client([{
        "update_id": 23,
        "message": {"chat": {"id": 88001}, "text": "/stop"},
    }])
    telegram.poll_once(client=c2, state_path=sp, users_db_path=udb)
    assert telegram.status("local", state_path=sp, users_db_path=udb)["connected"] is False
    assert "قطع شد" in s2[0]["text"]


def test_expired_link_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    sp = tmp_path / "telegram.json"
    udb = tmp_path / "users.db"

    link = telegram.create_link("local", state_path=sp)
    st = telegram.load_state(sp)
    st["pending_links"][link["code"]]["expires_at"] = time.time() - 5
    telegram.save_state(st, sp)

    client, sent = _make_client([{
        "update_id": 1,
        "message": {"chat": {"id": 777}, "text": f"/start {link['code']}"},
    }])
    telegram.poll_once(client=client, state_path=sp, users_db_path=udb)
    assert telegram.status("local", state_path=sp, users_db_path=udb)["connected"] is False
    assert "نامعتبر یا منقضی" in sent[0]["text"]


def test_multi_user_and_bale_telegram_independence(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    monkeypatch.setenv("BALE_BOT_TOKEN", "123:bale-test")
    tg_sp = tmp_path / "telegram.json"
    bale_sp = tmp_path / "bale.json"
    udb = tmp_path / "users.db"
    u1 = user_store.create_user("reza", "pass12345678", path=udb)["id"]
    u2 = user_store.create_user("sara", "pass12345678", path=udb)["id"]

    # User 1 connects Telegram; User 2 connects Bale — blobs stay strictly separate.
    l_tg = telegram.create_link(u1, state_path=tg_sp)
    l_bale = bale.create_link(u2, state_path=bale_sp)

    c_tg, _ = _make_client([{
        "update_id": 5,
        "message": {"chat": {"id": 6001}, "from": {"username": "reza_tg"},
                    "text": f"/start {l_tg['code']}"},
    }])
    c_bale, _ = _make_client([{
        "update_id": 6,
        "message": {"chat": {"id": 7001}, "from": {"username": "sara_bale"},
                    "text": f"/start {l_bale['code']}"},
    }])
    telegram.poll_once(client=c_tg, state_path=tg_sp, users_db_path=udb)
    bale.poll_once(client=c_bale, state_path=bale_sp, users_db_path=udb)

    assert telegram.status(u1, state_path=tg_sp, users_db_path=udb)["connected"] is True
    assert telegram.status(u2, state_path=tg_sp, users_db_path=udb)["connected"] is False
    assert bale.status(u1, state_path=bale_sp, users_db_path=udb)["connected"] is False
    assert bale.status(u2, state_path=bale_sp, users_db_path=udb)["connected"] is True
    assert [uid for uid, _ in telegram.all_connected_users(
        state_path=tg_sp, users_db_path=udb)] == [u1]
    assert telegram.send_test(u1, client=c_tg, state_path=tg_sp, users_db_path=udb)["ok"] is True
    assert telegram.send_test(u2, client=c_tg, state_path=tg_sp, users_db_path=udb)["ok"] is False


def test_proxy_and_custom_api_base_are_forwarded(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    monkeypatch.setenv("TELEGRAM_API_BASE", "https://tg-relay.example.com/")
    monkeypatch.setenv("TELEGRAM_PROXY", "socks5h://127.0.0.1:1080")

    captured: list[dict] = []

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True, "result": {"message_id": 1}}

    def fake_post(url, **kwargs):
        captured.append({"url": url, **kwargs})
        return _FakeResp()

    monkeypatch.setattr("live.messenger_bot.requests.post", fake_post)
    res = telegram.send_message(1, "سلام")
    assert res["ok"] is True
    assert len(captured) == 1
    assert captured[0]["url"] == "https://tg-relay.example.com/bot999:tg-test/sendMessage"
    assert captured[0]["proxies"] == {
        "http": "socks5h://127.0.0.1:1080",
        "https": "socks5h://127.0.0.1:1080",
    }


def test_evaluate_and_dispatch_alerts_and_watchlist_news_with_dedup(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    sp = tmp_path / "telegram.json"
    udb = tmp_path / "users.db"
    monkeypatch.setattr(telegram, "STATE_PATH", sp)
    monkeypatch.setattr(user_store, "USERS_DB_PATH", udb)

    monkeypatch.setattr(AF, "WATCHLIST_PATH", tmp_path / "watchlist.json")
    monkeypatch.setattr(AF, "ALERT_RULES_PATH", tmp_path / "alert_rules.json")
    monkeypatch.setattr(AF, "ALERT_LOG_PATH", tmp_path / "alert_log.json")
    monkeypatch.setattr(AF, "ALERT_STUDIO_PATH", tmp_path / "alert_studio.json")

    telegram.save_user_state("local", {
        "chat_id": 4343, "telegram_username": "tester_tg", "first_name": "T",
        "connected_at": "2026-12-15T10:00:00",
        "prefs": {"studio_alerts": True, "simple_alerts": True, "watchlist_news": True},
        "sent_news_keys": [],
    }, state_path=sp)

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
    AF._write_json(AF.ALERT_RULES_PATH, {"rules": [{
        "symbol": "فولاد", "kind": "price_above", "value": 5200.0,
        "note": "مقاومت", "cooldown_min": 60, "enabled": True,
    }]})

    client, sent = _make_client()
    r1 = telegram.evaluate_and_dispatch(
        client=client, state_path=sp, users_db_path=udb, db_path=db_path)
    assert r1["ok"] is True and r1["sent"] == 3
    texts = "\n".join(m["text"] for m in sent)
    assert "فولاد" in texts
    assert "افزایش صادرات" in texts
    assert "\u200c" not in sent[2]["text"]

    r2 = telegram.evaluate_and_dispatch(
        client=client, state_path=sp, users_db_path=udb, db_path=db_path)
    assert r2["sent"] == 0


def test_telegram_http_routes_and_ui_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:tg-test")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "hamrah_tg_bot")
    monkeypatch.setattr(telegram, "STATE_PATH", tmp_path / "telegram.json")
    monkeypatch.setattr(auth, "ENABLED", False)

    client = TestClient(api.app)
    st = client.get("/api/telegram/status").json()
    assert st["ok"] and st["configured"] is True and st["connected"] is False

    lk = client.post("/api/telegram/link").json()
    assert lk["ok"] and lk["deep_link"].startswith("https://t.me/hamrah_tg_bot?start=")

    pr = client.post("/api/telegram/prefs", json={"watchlist_news": False}).json()
    assert pr["prefs"]["watchlist_news"] is False and pr["prefs"]["studio_alerts"] is True

    assert client.post("/api/telegram/test").status_code == 422
    assert client.post("/api/telegram/disconnect").status_code == 200

    root = Path(__file__).resolve().parent.parent
    html = (root / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "live" / "static" / "app.js").read_text(encoding="utf-8")
    for elem_id in ("tg-card", "tg-badge", "tg-link-btn", "tg-test-btn",
                    "tg-disconnect-btn", "tg-pref-studio", "tg-pref-simple",
                    "tg-pref-news"):
        assert f'id="{elem_id}"' in html
    assert "/api/telegram/status" in js
    assert "/api/telegram/link" in js
