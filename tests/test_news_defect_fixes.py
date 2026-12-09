"""Phase 4D — regressions for three evidence-confirmed news defects.

1. RSSHub fallback wrote raw RFC-822 into `posted_at`.
2. Lexicon symbol attribution used first-match-wins.
3. One syndicated story produced several independent events.

All databases are temporary; all HTTP is mocked. No production inference.
"""

from __future__ import annotations

import sqlite3

from live import db, events
from live.sources import telegram_web

# ---------------------------------------------------------------------------
# 1. Timestamp normalisation
# ---------------------------------------------------------------------------


def test_rsshub_pubdate_is_normalised_to_iso(monkeypatch):
    body = """<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>خبر بورس امروز</title><link>https://example.test/1</link>
    <pubDate>Tue, 24 Nov 2026 10:03:23 GMT</pubDate></item>
    </channel></rss>"""

    class Resp:
        status_code = 200
        text = body

    monkeypatch.setattr(telegram_web.requests, "get", lambda *a, **k: Resp())
    rows = telegram_web.fetch_rsshub("tsepress")

    assert len(rows) == 1
    posted = rows[0]["posted_at"]
    assert posted and "GMT" not in posted
    assert posted.startswith("2026-11-24T10:03:23"), posted


def test_rsshub_unparseable_date_does_not_emit_garbage(monkeypatch):
    body = """<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>خبر بورس</title><link>https://example.test/2</link>
    <pubDate>not a date</pubDate></item></channel></rss>"""

    class Resp:
        status_code = 200
        text = body

    monkeypatch.setattr(telegram_web.requests, "get", lambda *a, **k: Resp())
    rows = telegram_web.fetch_rsshub("tsepress")
    assert rows[0]["posted_at"] is None


# ---------------------------------------------------------------------------
# 2. Contextual symbol attribution
# ---------------------------------------------------------------------------


def test_lexicon_does_not_take_first_symbol_from_a_multi_ticker_headline():
    text = ("#فملی در این دقایق پایانی به سمت صف خرید رنج مثبت شده / "
            "فارس و فولاد همچنان صف فروش @TsePress")
    evs = events.extract_lexicon(text)
    assert evs
    # Two supported tickers (فولاد and فملی) means ambiguity, not first-match.
    # The old code tagged this event فولاد because it appeared first.
    assert all(e["symbol"] is None for e in evs)
    assert not any(e["symbol"] == "فولاد" for e in evs)


def test_lexicon_returns_none_when_two_symbols_are_equally_supported():
    text = ("در بورس امروز صف خرید سنگینی برای #فملی و #کچاد شکل گرفت "
            "و معاملاتدو نماد با رشد همراه شد")
    evs = events.extract_lexicon(text)
    assert evs
    assert all(e["symbol"] is None for e in evs)


def test_lexicon_still_attaches_a_single_well_supported_symbol():
    text = "نماد فولاد مبارکه افزایش سرمایه ۴۰ درصدی را تصویب کرد"
    evs = events.extract_lexicon(text)
    assert any(e["symbol"] == "فولاد" for e in evs)


# ---------------------------------------------------------------------------
# 3. Cross-channel duplicate suppression
# ---------------------------------------------------------------------------


def test_syndicated_story_produces_one_event(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))

    text = "🔴 بازگشایی منفی صندوق‌های طلا @TsePress"
    with real_session(path) as con:
        for ch, mid in (("tsepress", "a"), ("twitter_bourse", "b")):
            con.execute(
                "INSERT INTO news_raw (channel,message_id,posted_at,text)"
                " VALUES (?,?,?,?)", (ch, mid, "2026-12-02T08:00:00+00:00", text))

    out = events.run_detailed("lexicon", limit=10)

    assert out["duplicates"] == 1
    assert out["processed"] == 2           # both records dispositioned
    con = sqlite3.connect(path)
    # One story may generate several rule events, but all must trace to a
    # single source record; the syndicated copy must not produce its own.
    assert con.execute(
        "SELECT COUNT(DISTINCT channel||message_id) FROM events").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM news_seen").fetchone()[0] == 2
    con.close()


def test_duplicate_across_ticks_is_not_rescored(tmp_path, monkeypatch):
    path = tmp_path / "paper.db"
    real_init, real_connect, real_session = db.init, db.connect, db.session
    real_init(path)
    monkeypatch.setattr(db, "init", lambda: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(path))

    text = "نماد فولاد مبارکه افزایش سرمایه ۴۰ درصدی را تصویب کرد"
    with real_session(path) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('sena','m1','2026-12-02T08:00:00+00:00',?)", (text,))
    events.run_detailed("lexicon", limit=10)

    with real_session(path) as con:
        con.execute(
            "INSERT INTO news_raw (channel,message_id,posted_at,text)"
            " VALUES ('irna','m2','2026-12-02T08:05:00+00:00',?)", (text,))
    out = events.run_detailed("lexicon", limit=10)

    assert out["duplicates"] == 1
    assert out["stored"] == 0
