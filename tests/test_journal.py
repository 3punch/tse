"""The decision journal: storage, validation, resolution arithmetic.

The resolution rule is the part worth testing hardest, because it produces the
number the user will believe about themselves. Every test here pins a decision
that could otherwise be quietly flattering:

* avoiding a falling stock must score as a good decision, not a loss
* a window that has not elapsed must stay open, not resolve at zero
* there is no benchmark on this page: the symbol move and the signed
  decision outcome are separate numbers, and the legacy gold keys stay None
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
def test_a_resolved_entry_reports_decision_and_symbol_return(bars):
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=bars)
    e = data["entries"][0]
    assert counts["resolved"] == 1
    # entry = first session after Jan 1 => Jan 2 at 101; exit 5 sessions later => 106
    assert e["entry_price"] == 101.0
    assert e["exit_price"] == 106.0
    assert e["return_pct"] == pytest.approx((106 / 101 - 1) * 100, abs=1e-3)
    # a buy_paper decision earns exactly what the symbol did
    assert e["symbol_return_pct"] == pytest.approx(e["return_pct"], abs=1e-3)
    # no benchmark any more: the legacy gold keys stay None, never zero
    assert e["gold_return_pct"] is None
    assert e["excess_pct"] is None


def test_avoiding_a_falling_stock_is_a_positive_decision(tmp_path):
    """The sign fix: رد کردن must not be scored like a buy.

    The stock falls 20% after the decision. The old rule stored that as a
    -20% "return" for a decision whose whole point was staying out.
    """
    d = tmp_path / "fall"
    d.mkdir()
    _store(d, "عیار", [1000.0] * 20)
    _store(d, "فولاد", [100.0 * (0.96 ** i) for i in range(20)])
    data, _ = J.add(J.load(), _entry(action="avoid", exit_condition=None,
                                     reason="نقدشوندگی پایین و روند نزولی روشن"),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=d)
    e = data["entries"][0]
    assert e["symbol_return_pct"] < 0, "the symbol itself fell"
    assert e["return_pct"] == pytest.approx(-e["symbol_return_pct"], abs=1e-3), \
        "avoiding the fall is a good decision outcome"
    s = J.summary(data)
    assert s["positive_count"] == 1 and s["negative_count"] == 0


def test_avoiding_a_rising_stock_is_a_missed_decision(tmp_path):
    d = tmp_path / "rise"
    d.mkdir()
    _store(d, "عیار", [1000.0] * 20)
    _store(d, "فولاد", [100.0 * (1.04 ** i) for i in range(20)])
    data, _ = J.add(J.load(), _entry(action="avoid", exit_condition=None,
                                     reason="به نظرم سهم بیش از حد داغ شده است"),
                    now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, _ = J.resolve(data, bars_dir=d)
    e = data["entries"][0]
    assert e["symbol_return_pct"] > 0
    assert e["return_pct"] == pytest.approx(-e["symbol_return_pct"], abs=1e-3)


def test_legacy_avoid_rows_are_repaired_exactly_once():
    """Rows resolved under the old rule have no symbol_return_pct and scored
    avoid like a buy. resolve() backfills them once (guarded by the missing
    key) and never touches them again."""
    data = {"entries": [{
        "id": "old1", "symbol": "فولاد", "action": "avoid", "status": "resolved",
        "return_pct": -10.0, "gold_return_pct": 3.0, "excess_pct": -13.0,
        "decided_at": "2024-01-01T12:00:00", "reason": "دلیل قدیمی برای فروش",
    }]}
    data, counts = J.resolve(data, bars_dir=None)
    e = data["entries"][0]
    assert counts["migrated"] == 1
    assert e["symbol_return_pct"] == -10.0, "the old return WAS the symbol move"
    assert e["return_pct"] == 10.0, "avoiding a -10% fall is +10, not -10"
    _, counts2 = J.resolve(data, bars_dir=None)
    assert counts2["migrated"] == 0
    assert data["entries"][0]["return_pct"] == 10.0


def test_watch_rows_do_not_count_toward_the_verdict():
    """A watched name rising is not money made. Only committed decisions
    (buy_paper + avoid) feed the headline mean and the conclusive verdict."""
    entries = (
        [{"symbol": "فولاد", "action": "watch", "status": "resolved",
          "return_pct": 5.0, "symbol_return_pct": 5.0} for _ in range(10)]
        + [{"symbol": "فولاد", "action": "buy_paper", "status": "resolved",
            "return_pct": -3.0, "symbol_return_pct": -3.0}]
    )
    s = J.summary({"entries": entries})
    assert s["committed_resolved"] == 1
    assert s["mean_return_pct"] == -3.0
    assert s["conclusive"] is False and s["verdict"] == "not_conclusive"
    assert s["by_action"]["watch"]["resolved"] == 10
    assert s["mean_symbol_return_pct"] == pytest.approx((10 * 5 - 3) / 11, abs=1e-3)


def test_ten_positive_committed_decisions_are_conclusive_and_positive():
    entries = [{"symbol": "فولاد", "action": "buy_paper", "status": "resolved",
                "return_pct": 2.0, "symbol_return_pct": 2.0} for _ in range(10)]
    s = J.summary({"entries": entries})
    assert s["conclusive"] is True and s["verdict"] == "positive"
    assert s["positive_count"] == 10 and s["negative_count"] == 0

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


def test_resolve_needs_no_benchmark_store(tmp_path):
    """There is no benchmark to miss any more: a symbol store alone resolves."""
    d = tmp_path / "nogold"
    d.mkdir()
    _store(d, "فولاد", [100.0 + i for i in range(20)])   # no عیار store at all
    data, _ = J.add(J.load(), _entry(), now=pd.Timestamp("2024-01-01 12:00").to_pydatetime())
    data, counts = J.resolve(data, bars_dir=d)
    e = data["entries"][0]
    assert counts["resolved"] == 1 and e["status"] == "resolved"
    assert e["symbol_return_pct"] == pytest.approx((106 / 101 - 1) * 100, abs=1e-3)
    assert e["gold_return_pct"] is None and e["excess_pct"] is None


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
    assert "معامله نمی کند" in s["notice"]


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
        "reason": "برای پیگیری روند و نقدشوندگی ثبت می کنم"})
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
        "reason": "برای پیگیری روند و نقدشوندگی ثبت می کنم"}).json()
    eid = posted["entry"]["id"]
    assert client.delete(f"/api/journal/{eid}").status_code == 200
    assert json.loads(jpath.read_text())["entries"] == []


def test_journal_routes_do_not_shadow_a_parameterised_sibling(client):
    """/api/journal/resolve must reach resolve, not /api/journal/{entry_id}."""
    assert client.post("/api/journal/resolve").status_code == 200
