"""Per-headline impact reasoning: validate, store and resume."""

from __future__ import annotations

import sqlite3
import time

from live import db, news_impact as NI


def _db(tmp_path):
    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "m1", "افزایش نرخ فروش فولاد اعلام شد"))
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "m2", "گزارش جدیدی منتشر شد"))
    con.commit()
    con.close()
    return path


def _client(**over):
    def client(prompt, schema):
        return {
            "results": [
                {"i": 1, "impacts": [{
                    "symbol": "فولاد", "direction": "positive",
                    "magnitude": 0.7, "confidence": 0.8,
                    "reason": "قیمت محصول بالا میرود",
                    "analysis": "افزایش نرخ فروش حاشیه سود را بالا میبرد و "
                                "اثر آن در گزارشیهای آتی دیده میشود.",
                }, {
                    "symbol": "دوغ", "direction": "positive",
                    "magnitude": 0.9, "confidence": 0.9,
                    "reason": "نماد ساختگی", "analysis": "باید رد شود چون نماد مجاز نیست.",
                }, {
                    "symbol": "فملی", "direction": "neutral",
                    "magnitude": 0.1, "confidence": 0.9,
                    "reason": "اثری ندارد", "analysis": "اثر خنثی نباید ذخیره شود.",
                }]},
                {"i": 2, "impacts": []},
            ]
        }
    return client


def test_analyze_validates_symbols_and_directions(tmp_path):
    path = _db(tmp_path)
    out = NI.analyze(client=_client(), only_linked=False, db_path=path)
    assert out["ok"] and out["analyzed"] == 2 and out["impacts"] == 1
    con = sqlite3.connect(path)
    rows = con.execute("SELECT symbol, direction, reason FROM news_impact").fetchall()
    assert rows == [("فولاد", "positive", "قیمت محصول بالا میرود")]
    runs = con.execute("SELECT COUNT(*) FROM news_impact_run").fetchone()[0]
    assert runs == 2
    con.close()


def test_resume_skips_analyzed_headlines_unless_forced(tmp_path):
    path = _db(tmp_path)
    NI.analyze(client=_client(), only_linked=False, db_path=path)
    again = NI.analyze(client=_client(), only_linked=False, db_path=path)
    forced = NI.analyze(client=_client(), only_linked=False, db_path=path,
                        force=True)
    assert again["headlines"] == 0
    assert forced["headlines"] == 2 and forced["analyzed"] == 2


def test_status_counts_runs_and_impacts(tmp_path):
    path = _db(tmp_path)
    NI.analyze(client=_client(), only_linked=False, db_path=path)
    s = NI.status(db_path=path)
    assert s["analyzed_headlines"] == 2
    assert s["impacts"] == 1
    assert s["by_direction"] == {"positive": 1}


def test_api_returns_reason_and_analysis(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from live import api_news_impact as API

    path = _db(tmp_path)
    NI.analyze(client=_client(), only_linked=False, db_path=path)
    real_connect = db.connect
    monkeypatch.setattr(API.db, "connect", lambda *a, **k: real_connect(path))
    app = FastAPI()
    app.include_router(API.router)
    r = TestClient(app).get("/api/news/impacts?symbol=فولاد")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["reason"] == "قیمت محصول بالا میرود"
    assert "حاشیه سود" in items[0]["analysis"]


def test_api_returns_reason_and_analysis(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from live import api_news_impact as API

    path = _db(tmp_path)
    NI.analyze(client=_client(), only_linked=False, db_path=path)
    real_connect = db.connect
    monkeypatch.setattr(API.db, "connect", lambda *a, **k: real_connect(path))
    app = FastAPI()
    app.include_router(API.router)
    r = TestClient(app).get("/api/news/impacts?symbol=فولاد")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["reason"] == "قیمت محصول بالا میرود"
    assert "حاشیه سود" in items[0]["analysis"]


def test_event_only_headline_is_eligible_for_news_tab(tmp_path):
    """The news tab is fed by events; those headlines need analysis too."""
    path = _db(tmp_path)
    con = db.connect(path)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "m3", "خبری که فقط رویداد استخراج کرده است"))
    con.execute("INSERT INTO events (channel,message_id,event_type,text) "
                "VALUES (?,?,?,?)",
                ("irna", "m3", "general", "خبری که فقط رویداد استخراج کرده است"))
    con.commit()
    con.close()
    out = NI.analyze(client=_client(), only_linked=True, db_path=path)
    assert out["ok"] and out["headlines"] == 1
    con = sqlite3.connect(path)
    assert con.execute(
        "SELECT COUNT(*) FROM news_impact_run WHERE message_id='m3'"
    ).fetchone()[0] == 1
    con.close()


def test_symbol_feed_includes_impact_only_headline(tmp_path):
    """A symbol can be affected without ever appearing in news_symbols."""
    from live import symbols

    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES (?,?,?,?)",
                ("irna", "m9", "خبری بدون پیوند نماد", "2026-12-12T10:00:00+03:30"))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "m9", "فولاد", "model", "positive", 0.4, 0.2,
         "دلیل کوتاه", "تحلیلی دربارهٔ مکانیزم اثر و افق زمانی", "test"))
    con.commit()
    rows = symbols.headlines_for(con, "فولاد", model_only=True,
                                 min_confidence=0.55)
    assert len(rows) == 1
    assert rows[0]["source"] == "impact"
    assert rows[0]["impact_reason"] == "دلیل کوتاه"
    con.close()


def test_shared_headline_reaches_each_affected_symbol(tmp_path):
    """One headline can have a model link for A and an impact row for B."""
    from live import symbols

    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES (?,?,?,?)",
                ("irna", "m10", "خبر مشترک", "2026-12-12T11:00:00+03:30"))
    con.execute("INSERT INTO news_symbols "
                "(channel,message_id,symbol,source,confidence) "
                "VALUES (?,?,?,?,?)", ("irna", "m10", "فولاد", "model", 0.9))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "m10", "شتران", "model", "positive", 0.5, 0.2,
         "دلیل مشترک", "تحلیلی دربارهٔ تأثیر بر پالایشگاه", "test"))
    con.commit()
    a = symbols.headlines_for(con, "فولاد", model_only=True, min_confidence=0.55)
    b = symbols.headlines_for(con, "شتران", model_only=True, min_confidence=0.55)
    assert len(a) == 1 and a[0]["source"] == "model"
    assert len(b) == 1 and b[0]["source"] == "impact"
    assert b[0]["impact_reason"] == "دلیل مشترک"
    con.close()


def test_shared_headline_reaches_each_affected_symbol(tmp_path):
    """One headline can have a model link for A and an impact row for B."""
    from live import symbols

    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES (?,?,?,?)",
                ("irna", "m10", "خبر مشترک", "2026-12-12T11:00:00+03:30"))
    con.execute("INSERT INTO news_symbols "
                "(channel,message_id,symbol,source,confidence) "
                "VALUES (?,?,?,?,?)", ("irna", "m10", "فولاد", "model", 0.9))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "m10", "شتران", "model", "positive", 0.5, 0.2,
         "دلیل مشترک", "تحلیلی دربارهٔ تأثیر بر پالایشگاه", "test"))
    con.commit()
    a = symbols.headlines_for(con, "فولاد", model_only=True, min_confidence=0.55)
    b = symbols.headlines_for(con, "شتران", model_only=True, min_confidence=0.55)
    assert len(a) == 1 and a[0]["source"] == "model"
    assert len(b) == 1 and b[0]["source"] == "impact"
    assert b[0]["impact_reason"] == "دلیل مشترک"
    con.close()


def test_large_batch_is_clamped_to_the_model_response_budget(tmp_path):
    """A requested batch of 8 must not silently drop headlines."""
    import re
    path = _db(tmp_path)
    con = db.connect(path)
    for i in range(6):
        con.execute("INSERT INTO news_raw (channel,message_id,text) "
                    "VALUES (?,?,?)", ("irna", f"x{i}", f"خبر {i}"))
    con.commit()
    con.close()
    sizes = []

    def client(prompt, schema):
        n = int(re.search(r"برای هر (\d+) خبر", prompt).group(1))
        sizes.append(n)
        return {"results": [{"i": i, "impacts": []} for i in range(1, n + 1)]}

    out = NI.analyze(client=client, only_linked=False, db_path=path,
                     batch_size=8)
    assert out["ok"] and out["headlines"] == 8
    assert sizes == [4, 4], "oversized batches must be split, not skipped"
    assert out["skipped_batches"] == 0


def test_all_ollama_callers_share_one_context_size():
    """Mixed num_ctx values make Ollama evict and reload the GPU model."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    events = (root / "live" / "events.py").read_text(encoding="utf-8")
    symbols = (root / "live" / "symbols.py").read_text(encoding="utf-8")
    impact = (root / "live" / "news_impact.py").read_text(encoding="utf-8")
    assert "OLLAMA_NUM_CTX" in events
    assert "E.OLLAMA_NUM_CTX" in symbols and "8192" not in symbols
    assert "E.OLLAMA_NUM_CTX" in impact
    assert "num_ctx" in events


def test_api_removes_stored_half_spaces_from_news_text(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from live import api_news_impact as API

    path = _db(tmp_path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text) VALUES (?,?,?)",
                ("irna", "z1", "خبر تحلیل\u200cشده دربارهٔ داده\u200cها"))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "z1", "فولاد", "model", "positive", 0.4, 0.7,
         "دلیل\u200cکوتاه", "تحلیل\u200cجامع دربارهٔ اثر", "test"))
    con.commit()
    con.close()
    real_connect = db.connect
    monkeypatch.setattr(API.db, "connect", lambda *a, **k: real_connect(path))
    app = FastAPI()
    app.include_router(API.router)
    r = TestClient(app).get("/api/news/impacts?message_id=z1")
    item = r.json()["items"][0]
    assert "\u200c" not in item["text"]
    assert "\u200c" not in item["reason"]
    assert "\u200c" not in item["analysis"]
    assert "خبر تحلیل شده" in item["text"]


def test_ollama_client_retries_truncated_json(monkeypatch):
    import requests

    posts = []

    class Resp:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": self.content}}

    def fake_post(url, *, json=None, timeout=None):
        posts.append(json)
        content = ('{"results": [{"i": 1,' if len(posts) == 1
                   else '{"results": []}')
        return Resp(content)

    monkeypatch.setattr(requests, "post", fake_post)
    out = NI._ollama_client("prompt", NI.IMPACT_SCHEMA)
    assert out == {"results": []}
    assert len(posts) == 2
    assert posts[0]["options"]["num_predict"] == 1600
    assert posts[1]["options"]["num_predict"] == 3200


def test_analyze_one_uses_compact_single_headline_budget(tmp_path, monkeypatch):
    path = _db(tmp_path)
    seen = []

    def client(prompt, schema, **kwargs):
        seen.append(kwargs.get("num_predict"))
        return {"results": [{"i": 1, "impacts": [{
            "symbol": "فولاد", "direction": "positive", "magnitude": 0.6,
            "confidence": 0.8, "reason": "دلیل کوتاه",
            "analysis": "تحلیل کوتاه دربارهٔ اثر خبر بر حاشیه سود.",
        }]}]}

    from live import events as E

    monkeypatch.setattr(E, "_probe_ollama", lambda timeout: (True, ""))
    monkeypatch.setattr(NI, "_ollama_client", client)
    out = NI.analyze_one(channel="irna", message_id="m1", force=True,
                         db_path=path)
    assert out["ok"] and seen == [900]


def test_analyze_one_closes_read_connection_before_model_call(tmp_path, monkeypatch):
    path = _db(tmp_path)
    real_connect = db.connect
    active = {"n": 0}

    class Tracked:
        def __init__(self, con):
            self._con = con
            self._closed = False
            active["n"] += 1

        def execute(self, *a, **k):
            return self._con.execute(*a, **k)

        def commit(self):
            return self._con.commit()

        def rollback(self):
            return self._con.rollback()

        def close(self):
            if not self._closed:
                self._closed = True
                active["n"] -= 1
            self._con.close()

    def counted(*args, **kwargs):
        return Tracked(real_connect(*args, **kwargs))

    monkeypatch.setattr(NI.db, "connect", counted)

    def client(prompt, schema):
        assert active["n"] == 0, "DB connection stayed open during model call"
        return {"results": [{"i": 1, "impacts": [{
            "symbol": "فولاد", "direction": "positive", "magnitude": 0.5,
            "confidence": 0.7, "reason": "دلیل", "analysis": "تحلیل کوتاه",
        }]}]}

    out = NI.analyze_one(channel="irna", message_id="m1", force=True,
                         db_path=path, client=client)
    assert out["ok"] is True


def test_analyze_one_retries_a_locked_write(tmp_path, monkeypatch):
    path = _db(tmp_path)
    real_connect = db.connect
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise sqlite3.OperationalError("database is locked")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(NI.db, "connect", flaky)

    def client(prompt, schema):
        return {"results": [{"i": 1, "impacts": []}]}

    out = NI.analyze_one(channel="irna", message_id="m1", force=True,
                         db_path=path, client=client)
    assert out["ok"] is True and calls["n"] >= 3


def test_analyze_one_falls_back_when_model_is_unavailable(tmp_path):
    path = _db(tmp_path)

    def broken(prompt, schema):
        raise RuntimeError("ollama down")

    out = NI.analyze_one(channel="irna", message_id="m1", client=broken,
                         force=True, db_path=path)
    assert out["ok"] is True and out["source"] == NI.SOURCE_LEXICON
    assert out["model"] == NI.FALLBACK_MODEL
    assert out["impacts"] and out["impacts"][0]["symbol"] == "فولاد"
    con = sqlite3.connect(path)
    src = con.execute("SELECT source FROM news_impact_run").fetchone()[0]
    assert src == NI.SOURCE_RETRY
    con.close()


def test_analyze_one_falls_back_on_invalid_model_response(tmp_path):
    path = _db(tmp_path)

    def invalid(prompt, schema):
        return {"unexpected": True}

    out = NI.analyze_one(channel="irna", message_id="m1", client=invalid,
                         force=True, db_path=path)
    assert out["ok"] is True and out["fallback_reason"] == "invalid model response"
    assert out["impacts"][0]["direction"] == "positive"


def test_batch_analysis_uses_lexicon_without_ollama(tmp_path, monkeypatch):
    from live import events as E

    path = _db(tmp_path)
    monkeypatch.setattr(E, "ollama_available", lambda *a, **k: False)
    out = NI.analyze(client=None, only_linked=False, db_path=path)
    assert out["ok"] is True and out["fallback"] is True
    assert out["analyzed"] == 2
    con = sqlite3.connect(path)
    sources = {r[0] for r in con.execute("SELECT source FROM news_impact_run")}
    assert sources == {NI.SOURCE_RETRY}
    con.close()


def test_single_headline_call_has_a_short_timeout(tmp_path, monkeypatch):
    import requests

    captured = []

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": '{"results": []}'}}

    def fake_post(url, json, timeout):
        captured.append(timeout)
        return Resp()

    monkeypatch.setattr(requests, "post", fake_post)
    NI._ollama_client("prompt", NI.IMPACT_SCHEMA,
                      num_predict=4096, timeout=30)
    assert captured == [30]


def test_analyze_one_records_honest_silence_when_no_lexicon_signal(tmp_path):
    path = _db(tmp_path)  # m2 has no direction/symbol signal

    def broken(prompt, schema):
        raise RuntimeError("offline")

    out = NI.analyze_one(channel="irna", message_id="m2", client=broken,
                         force=True, db_path=path)
    assert out["ok"] is True and out["impacts"] == []
    assert out["source"] == NI.SOURCE_LEXICON
    con = sqlite3.connect(path)
    assert con.execute("SELECT n_impacts FROM news_impact_run").fetchone()[0] == 0
    con.close()


def test_lexicon_fallback_finds_direct_symbol_mention(tmp_path, monkeypatch):
    from live import events as E

    monkeypatch.setattr(E, "match_symbols", lambda text: [])
    out = NI.lexicon_impacts("افزایش نرخ فروش فولاد اعلام شد", ["فولاد", "وبملت"])
    assert len(out) == 1 and out[0]["symbol"] == "فولاد"
    assert out[0]["direction"] == "positive"


def test_symbol_feed_shows_lexicon_source_impact(tmp_path):
    """Manual fallback analysis must be visible on the per-symbol news card."""
    from live import symbols

    path = tmp_path / "paper.db"
    db.init(path)
    con = db.connect(path)
    NI.init(con)
    con.execute("INSERT INTO news_raw (channel,message_id,text,posted_at) "
                "VALUES (?,?,?,?)",
                ("irna", "m11", "افزایش نرخ فولاد", "2026-12-15T10:00:00+03:30"))
    con.execute(
        "INSERT INTO news_impact (channel,message_id,symbol,source,direction,"
        "magnitude,confidence,reason,analysis,model) VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("irna", "m11", "فولاد", "lexicon", "positive", 0.3, 0.45,
         "واژهٔ افزایش دیده شد", "تحلیل واژگانی خبر", NI.FALLBACK_MODEL))
    con.commit()
    rows = symbols.headlines_for(con, "فولاد", model_only=True,
                                 min_confidence=0.0)
    assert len(rows) == 1
    assert rows[0]["impact_reason"] == "واژهٔ افزایش دیده شد"
    assert rows[0]["impact_model"] == NI.FALLBACK_MODEL
    con.close()


def test_status_and_analyze_one_retry_after_model_failure(tmp_path):
    """A failed model attempt is retryable, not a completed lexicon run."""
    path = _db(tmp_path)

    def broken(prompt, schema):
        raise RuntimeError("offline")

    first = NI.analyze_one(channel="irna", message_id="m1", client=broken,
                           force=True, db_path=path)
    assert first["ok"] and first["source"] == NI.SOURCE_LEXICON
    assert first["status"] == "inconclusive"

    st = NI.status(db_path=path)
    assert st["analyzed_headlines"] == 0
    assert st["impacts"] == 1
    assert st["by_direction"] == {"positive": 1}

    # force=False must NOT treat the retry marker as a finished analysis.
    retry = NI.analyze_one(channel="irna", message_id="m1", client=broken,
                           force=False, db_path=path)
    assert retry["ok"] and retry.get("already") is not True
    assert retry["impacts"][0]["symbol"] == "فولاد"

    # A successful model call clears the retry marker and persists a run.
    def fixed(prompt, schema):
        return {"results": [{"i": 1, "impacts": []}]}

    done = NI.analyze_one(channel="irna", message_id="m1", client=fixed,
                          force=False, db_path=path)
    assert done["ok"] and done["status"] == "ok" and done["model"] != NI.FALLBACK_MODEL
    con = sqlite3.connect(path)
    assert {r[0] for r in con.execute("SELECT source FROM news_impact_run")} == {"model"}
    con.close()


def test_news_impact_routes_do_not_block_event_loop_and_auto_starts(
    tmp_path, monkeypatch
):
    import inspect
    import threading
    from live import api_news_impact as API, events as E, news_impact_auto as AUTO

    assert not inspect.iscoroutinefunction(API.api_news_impact_analyze)
    assert not inspect.iscoroutinefunction(API.api_news_impact_auto_set)

    monkeypatch.setattr(AUTO, "STATE_PATH", tmp_path / "auto.json")
    monkeypatch.setattr(NI, "status", lambda: {"ok": True, "analyzed_headlines": 0, "impacts": 0})
    E._OLLAMA_STATE["ok"] = False
    AUTO._wake.clear()

    ran = threading.Event()
    stop = threading.Event()
    monkeypatch.setattr(AUTO, "tick", lambda: (ran.set(), stop.set(), {"ok": True})[2])
    t = threading.Thread(target=AUTO.loop, args=(stop,), daemon=True)
    # Seed as disabled first so loop enters its wait, then toggle on.
    AUTO.set_enabled(False)
    t.start()
    st = AUTO.set_enabled(True)
    assert st["enabled"] is True
    assert E._OLLAMA_STATE["ok"] is None
    assert ran.wait(timeout=3.0)
    t.join(timeout=2.0)






def test_analyze_one_warms_idle_model_before_direct_call(tmp_path, monkeypatch):
    from live import events as E

    path = _db(tmp_path)
    seen = []

    def probe(timeout):
        seen.append(timeout)
        return True, ""

    def model(prompt, schema, **kwargs):
        return {"results": [{"i": 1, "impacts": []}]}

    monkeypatch.setattr(E, "_probe_ollama", probe)
    monkeypatch.setattr(NI, "_ollama_client", model)
    out = NI.analyze_one(channel="irna", message_id="m1", force=True,
                         db_path=path)
    assert out["ok"] and out["model"] == E.OLLAMA_MODEL
    assert seen and seen[0] >= 60


def test_analyze_one_skips_model_call_when_warmup_fails(tmp_path, monkeypatch):
    from live import events as E

    path = _db(tmp_path)
    called = []
    monkeypatch.setattr(E, "_probe_ollama", lambda timeout: (False, "offline"))

    def model(prompt, schema, **kwargs):
        called.append(True)
        return {"results": []}

    monkeypatch.setattr(NI, "_ollama_client", model)
    out = NI.analyze_one(channel="irna", message_id="m1", force=True,
                         db_path=path)
    assert out["ok"] and out["model"] == NI.FALLBACK_MODEL
    assert "offline" in out["fallback_reason"] and called == []


def test_ollama_keepalive_pings_within_keepalive_window(monkeypatch):
    from live import events as E

    stop = __import__("threading").Event()
    calls = []
    monkeypatch.setattr(E, "KEEPALIVE_PING_S", "600")
    monkeypatch.setattr(E, "_probe_ollama",
                        lambda timeout: calls.append(timeout) or (True, ""))
    t = E.start_keepalive(stop)
    for _ in range(50):
        if calls:
            break
        time.sleep(0.05)
    stop.set()
    assert calls and calls[0] <= 120
    assert t is not None and t.daemon


def test_retry_cooldown_skips_recent_failed_headline(tmp_path, monkeypatch):
    from live import events as E

    path = _db(tmp_path)
    monkeypatch.setattr(E, "ollama_available", lambda *a, **k: False)
    first = NI.analyze(only_linked=False, db_path=path)
    assert first["analyzed"] == 2
    second = NI.analyze(only_linked=False, db_path=path)
    assert second["headlines"] == 0


def test_single_headline_output_is_capped_to_three_symbols(tmp_path):
    path = _db(tmp_path)

    def many(prompt, schema):
        return {"results": [{"i": 1, "impacts": [
            {"symbol": s, "direction": "positive", "magnitude": 0.6,
             "confidence": 0.7, "reason": "دلیل کوتاه", "analysis": "تحلیل اثر خبر بر سود company"}
            for s in ("فولاد", "وبملت", "خساپا", "شبندر", "فارس")
        ]}]}

    out = NI.analyze_one(channel="irna", message_id="m1", client=many,
                         force=True, db_path=path)
    assert out["ok"] and len(out["impacts"]) == 3
