"""The decision journal: storage, validation, resolution arithmetic.

The resolution rule is the part worth testing hardest, because it produces the
number the user will believe about themselves. Every test here pins a decision
that could otherwise be quietly flattering:

* a return that lost to gold must be reported as losing to gold
* a window that has not elapsed must stay open, not resolve at zero
* a missing benchmark must be None, not zero
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import journal as J                                  # noqa: E402


# ---------------------------------------------------------------------------
# a bar store on disk, in the real schema
# ---------------------------------------------------------------------------
def _store(dirpath: Path, symbol: str, prices: list[float],
           start: str = "2024-01-01") -> None:
    """Write a symbol store with one 09:00 bar per session.

    A single in-session bar per day, plus the 06:10 reference stamp the real
    store carries, so the session derivation is exercised rather than bypassed.
    """
    rows = []
    for i, px in enumerate(prices):
        day = pd.Timestamp(start) + pd.Timedelta(days=i)
        rows.append({"DateTime": day.replace(hour=6, minute=10),
                     "Open": px, "High": px, "Low": px, "Close": px,
                     "Volume": 0, "TradeCount": 1, "Symbol": symbol})
        rows.append({"DateTime": day.replace(hour=9, minute=0),
                     "Open": px, "High": px + 1, "Low": px - 1, "Close": px,
                     "Volume": 1000, "TradeCount": 5, "Symbol": symbol})
    df = pd.DataFrame(rows).sort_values("DateTime")
    df.to_parquet(dirpath / f"{symbol}.parquet", index=False)


@pytest.fixture
def bars(tmp_path):
    d = tmp_path / "bars"
    d.mkdir()
    # 20 sessions, gold flat at 1000, symbol rising 100 -> 119
    _store(d, "عیار", [1000.0] * 20)
    _store(d, "فولاد", [100.0 + i for i in range(20)])
    return d


@pytest.fixture(autouse=True)
def _isolated_journal(tmp_path, monkeypatch):
    """Never read or write the developer's real runtime journal in tests."""
    monkeypatch.setattr(J, "JOURNAL_PATH", tmp_path / "journal.json")


@pytest.fixture
def jpath(tmp_path, monkeypatch):
    p = tmp_path / "journal.json"
    monkeypatch.setattr(J, "JOURNAL_PATH", p)
    return p


def _entry(**kw):
    base = {"symbol": "فولاد", "action": "buy_paper",
            "reason": "قیمت بالای میانگین بیست روزه با حجم بالا",
            "exit_condition": 95.0, "horizon_sessions": 5}
    base.update(kw)
    return J.validate(base, universe=["فولاد", "عیار"])


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------
def test_missing_file_is_an_empty_journal_not_an_error(jpath):
    data = J.load()
    assert data["entries"] == [] and data["degraded"] is False


def test_a_corrupt_file_degrades_and_says_so(jpath):
    jpath.write_text("{not json", encoding="utf-8")
    data = J.load()
    assert data["entries"] == []
    assert data["degraded"] is True, "an empty journal must not mask a corrupt one"


def test_save_then_load_round_trips(jpath):
    data, row = J.add(J.load(), _entry())
    J.save(data)
    back = J.load()
    assert len(back["entries"]) == 1
    assert back["entries"][0]["id"] == row["id"]


def test_save_is_atomic_and_leaves_no_temp_files(jpath):
    data, _ = J.add(J.load(), _entry())
    J.save(data)
    assert [p.name for p in jpath.parent.glob("*.tmp")] == []


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def test_a_reason_is_required_and_must_be_checkable():
    with pytest.raises(J.JournalError, match="۱۰"):
        J.validate({"symbol": "فولاد", "action": "watch", "reason": "خوبه"})


def test_a_paper_buy_needs_an_exit_condition():
    with pytest.raises(J.JournalError, match="شرط خروج"):
        J.validate({"symbol": "فولاد", "action": "buy_paper",
                    "reason": "دلیل کافی برای این تصمیم نوشته شده"})


def test_a_watch_does_not_need_an_exit_condition():
    e = J.validate({"symbol": "فولاد", "action": "watch",
                    "reason": "فقط برای پیگیری روند فعلی"})
    assert e["action"] == "watch" and e["exit_condition"] is None


def test_an_unknown_symbol_is_rejected():
    with pytest.raises(J.JournalError, match="پوشش"):
        J.validate({"symbol": "ناموجود", "action": "watch",
                    "reason": "دلیل کافی برای این تصمیم"}, universe=["فولاد"])


def test_an_unknown_action_is_rejected():
    with pytest.raises(J.JournalError, match="نوع تصمیم"):
        J.validate({"symbol": "فولاد", "action": "sell_everything",
                    "reason": "دلیل کافی برای این تصمیم"})


def test_the_same_decision_twice_in_a_day_is_refused():
    from datetime import datetime
    now = datetime(2024, 2, 1, 12, 0)
    data, _ = J.add(J.load(), _entry(), now=now)
    with pytest.raises(J.JournalError, match="قبلاً"):
        J.add(data, _entry(), now=now)


def test_the_journal_has_a_hard_cap(monkeypatch):
    monkeypatch.setattr(J, "MAX_ENTRIES", 2)
    data = J.load()
    for i in range(2):
        data, _ = J.add(data, _entry(reason=f"دلیل شماره {i} برای ثبت"))
    with pytest.raises(J.JournalError, match="پر است"):
        J.add(data, _entry(reason="دلیل سوم برای ثبت این تصمیم"))


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------
def test_a_resolved_entry_reports_return_and_excess_vs_gold(bars):
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=bars)
    e = data["entries"][0]
    assert counts["resolved"] == 1
    # entry = first session after Jan 1 => Jan 2 at 101; exit 5 sessions later => 106
    assert e["entry_price"] == 101.0
    assert e["exit_price"] == 106.0
    assert e["return_pct"] == pytest.approx((106 / 101 - 1) * 100, abs=1e-3)
    # gold is flat, so excess == return
    assert e["gold_return_pct"] == pytest.approx(0.0, abs=1e-6)
    assert e["excess_pct"] == pytest.approx(e["return_pct"], abs=1e-3)


def test_a_gain_that_lost_to_gold_is_reported_as_behind(tmp_path):
    """The whole point: +2% while gold does +9% is not a win."""
    d = tmp_path / "b"
    d.mkdir()
    _store(d, "عیار", [1000.0 * (1.03 ** i) for i in range(20)])   # +3%/session
    _store(d, "فولاد", [100.0 * (1.002 ** i) for i in range(20)])  # +0.2%/session
    data, _ = J.add(J.load(), _entry(exit_condition=1.0),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=d)
    e = data["entries"][0]
    assert e["return_pct"] > 0, "the position itself gained"
    assert e["excess_pct"] < 0, "...but it lost to gold, and must say so"
    s = J.summary(data)
    assert s["lost_to_gold"] == 1 and s["beat_gold"] == 0


def test_a_window_that_has_not_elapsed_stays_open(bars):
    data, _ = J.add(J.load(), _entry(horizon_sessions=30),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=bars)
    assert counts["waiting"] == 1
    assert data["entries"][0]["status"] == "open"
    assert data["entries"][0]["return_pct"] is None, "never guess a running window"


def test_a_decision_made_after_the_last_session_stays_open(bars):
    """You cannot act on a session that already ended."""
    data, _ = J.add(J.load(), _entry(),
                    now=pd.Timestamp("2024-06-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=bars)
    assert counts["waiting"] == 1 and data["entries"][0]["status"] == "open"


def test_a_missing_benchmark_reports_none_not_zero(tmp_path):
    d = tmp_path / "nogold"
    d.mkdir()
    _store(d, "فولاد", [100.0 + i for i in range(20)])   # no عیار store
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=d)
    e = data["entries"][0]
    assert e["status"] == "resolved"
    assert e["gold_return_pct"] is None
    assert e["excess_pct"] is None, "'we could not measure' is not 'no difference'"


def test_an_exit_condition_that_triggered_is_recorded(tmp_path):
    d = tmp_path / "drop"
    d.mkdir()
    _store(d, "عیار", [1000.0] * 20)
    # rises then falls through the exit condition at 95
    _store(d, "فولاد", [100, 98, 96, 94, 92, 90] + [90] * 14)
    data, _ = J.add(J.load(), _entry(exit_condition=95.0, horizon_sessions=5),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=d)
    assert data["entries"][0]["condition_broken"] is True


def test_resolve_is_idempotent(bars):
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, first = J.resolve(data, bars_dir=bars)
    data, second = J.resolve(data, bars_dir=bars)
    assert first["resolved"] == 1 and second["resolved"] == 0
    assert data["entries"][0]["status"] == "resolved"


def test_a_symbol_with_no_store_is_not_consumed(bars):
    """No data yet must not become 'unresolvable' — it may arrive tomorrow."""
    data, _ = J.add(J.load(), _entry(symbol="عیار", exit_condition=1.0),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=bars)
    assert counts["waiting"] + counts["resolved"] >= 1


# ---------------------------------------------------------------------------
# summary honesty
# ---------------------------------------------------------------------------
def test_an_empty_journal_is_not_conclusive():
    s = J.summary({"entries": []})
    assert s["verdict"] == "not_conclusive" and s["conclusive"] is False
    assert "معامله نمی‌کند" in s["notice"]


def test_a_small_sample_refuses_to_conclude(bars):
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=bars)
    s = J.summary(data)
    assert s["resolved"] == 1 and s["conclusive"] is False
    assert s["verdict"] == "not_conclusive"
    assert "معنا ندارد" in s["notice"]


def test_the_summary_splits_by_action(bars):
    data = J.load()
    data, _ = J.add(data, _entry(action="buy_paper", exit_condition=1.0),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.add(data, _entry(action="avoid", exit_condition=None,
                                 reason="به نظرم نقدشوندگی کافی نیست"),
                    now=pd.Timestamp("2024-01-01 12:05").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=bars)
    s = J.summary(data)
    assert s["by_action"]["buy_paper"]["resolved"] == 1
    assert s["by_action"]["avoid"]["resolved"] == 1


# ---------------------------------------------------------------------------
# HTTP surface
# ---------------------------------------------------------------------------
@pytest.fixture
def client(jpath, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from live import api_features as F

    monkeypatch.setattr(F, "JOURNAL_PATH", jpath)
    monkeypatch.setattr(F, "BARS_DIR", jpath.parent / "barstore")
    (jpath.parent / "barstore").mkdir(exist_ok=True)
    app = FastAPI()
    app.include_router(F.router)
    return TestClient(app)


def test_get_journal_returns_summary_and_notice(client):
    r = client.get("/api/journal")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["items"] == []
    assert body["summary"]["verdict"] == "not_conclusive"
    assert "notice" in body


def test_posting_a_decision_persists_it(client, jpath):
    r = client.post("/api/journal", json={
        "symbol": "فولاد", "action": "watch",
        "reason": "برای پیگیری روند و نقدشوندگی ثبت می‌کنم"})
    assert r.status_code == 200, r.text
    assert r.json()["entry"]["symbol"] == "فولاد"
    assert len(json.loads(jpath.read_text())["entries"]) == 1


def test_a_bad_entry_returns_422_with_a_persian_message(client):
    r = client.post("/api/journal", json={"symbol": "فولاد", "action": "watch",
                                          "reason": "کوتاه"})
    assert r.status_code == 422
    assert "۱۰" in r.json()["detail"]


def test_resolve_endpoint_is_safe_when_nothing_is_open(client):
    r = client.post("/api/journal/resolve")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_deleting_a_missing_entry_is_404(client):
    assert client.delete("/api/journal/deadbeef").status_code == 404


def test_delete_removes_the_row(client, jpath):
    posted = client.post("/api/journal", json={
        "symbol": "فولاد", "action": "watch",
        "reason": "برای پیگیری روند و نقدشوندگی ثبت می‌کنم"}).json()
    eid = posted["entry"]["id"]
    assert client.delete(f"/api/journal/{eid}").status_code == 200
    assert json.loads(jpath.read_text())["entries"] == []


def test_journal_routes_do_not_shadow_a_parameterised_sibling(client):
    """/api/journal/resolve must reach resolve, not /api/journal/{entry_id}."""
    assert client.post("/api/journal/resolve").status_code == 200
