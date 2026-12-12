"""HTTP surface for the calendar, and the market-status contract it replaced.

Two things are pinned here that are easy to regress:

1. `_market_status` still answers only "open"/"closed". Callers branch on those
   two strings; adding a third state there broke a documented expectation once.
   The richer state lives on `/api/calendar/today`.
2. The calendar routes are literal paths on a router that already owns
   parameterised routes. A literal path declared after `/api/bars/{symbol}` is
   swallowed by it, which has already cost one debugging session in this repo.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import api
from live import calendar_ir as C


@pytest.fixture(scope="module")
def client():
    return TestClient(api.app)


# ---------------------------------------------------------------------------
# Route registration
# ---------------------------------------------------------------------------

def test_calendar_routes_are_registered():
    # Via the OpenAPI schema: `app.routes` also holds router wrappers that have
    # no `.path`, so walking it directly is not a stable contract here.
    paths = set(api.app.openapi()["paths"])
    for route in ("/api/calendar/today", "/api/calendar/month",
                  "/api/calendar/sessions", "/api/calendar/holidays",
                  "/api/calendar/audit"):
        assert route in paths, f"{route} is not registered"


def test_calendar_routes_resolve_to_their_own_handlers(client):
    """A literal path declared after a parameterised one gets swallowed.

    `/api/bars/{symbol}` lives on the same router; if the calendar block were
    declared before it, or a wildcard added later, these would start answering
    with a symbol lookup instead.
    """
    d = client.get("/api/calendar/audit").json()
    assert "summary" in d, "the audit route answered as something else"
    assert "coverage" in d and "notice" in d


# ---------------------------------------------------------------------------
# /api/calendar/today
# ---------------------------------------------------------------------------

def test_today_shape(client):
    r = client.get("/api/calendar/today")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    for key in ("today", "today_fa", "weekday_fa", "state", "is_session",
                "certain", "reason", "reason_fa", "next_session",
                "session_window", "coverage"):
        assert key in d, f"missing {key}"
    assert d["state"] in {"open", "pre_open", "closed"}


def test_today_never_claims_a_certain_open_day(client):
    """Today is past the bar store, so an open answer must be a prediction."""
    d = client.get("/api/calendar/today").json()
    if d["is_session"]:
        assert d["certain"] is False
    assert d["next_session"] is None or d["next_session"]["in_days"] >= 1


# ---------------------------------------------------------------------------
# /api/calendar/month
# ---------------------------------------------------------------------------

def test_month_grid_defaults_to_the_current_jalali_month(client):
    d = client.get("/api/calendar/month").json()
    assert d["ok"] is True
    assert 1 <= d["jalali"]["month"] <= 12
    assert 1390 <= d["jalali"]["year"] <= 1420
    assert all(len(w) == 7 for w in d["weeks"])


def test_month_grid_for_a_named_month(client):
    d = client.get("/api/calendar/month", params={"year": 1405, "month": 9}).json()
    assert d["jalali"] == {"year": 1405, "month": 9}
    days = [c["day"] for w in d["weeks"] for c in w if not c.get("empty")]
    assert days == list(range(1, 31))
    assert d["title_fa"] == "آذر ۱۴۰۵"


def test_month_counts_are_internally_consistent(client):
    d = client.get("/api/calendar/month", params={"year": 1405, "month": 9}).json()
    cells = [c for w in d["weeks"] for c in w if not c.get("empty")]
    assert d["counts"]["sessions"] == sum(1 for c in cells if c["is_session"])
    assert d["counts"]["holidays"] == sum(1 for c in cells if c["reason"] == "holiday")
    assert sum(d["counts"].values()) <= len(cells)


def test_month_rejects_an_out_of_range_jalali_year(client):
    assert client.get("/api/calendar/month",
                      params={"year": 1200, "month": 1}).status_code == 422
    assert client.get("/api/calendar/month",
                      params={"year": 1405, "month": 13}).status_code == 422


# ---------------------------------------------------------------------------
# /api/calendar/sessions
# ---------------------------------------------------------------------------

def test_sessions_range(client):
    d = client.get("/api/calendar/sessions",
                   params={"start": "2026-11-21", "end": "2026-12-21"}).json()
    assert d["ok"] is True
    assert d["count"] == len(d["sessions"])
    assert d["sessions"] == sorted(d["sessions"])
    for iso in d["sessions"]:
        assert datetime.fromisoformat(iso).weekday() not in (3, 4)


def test_sessions_next_n_are_all_in_the_future(client):
    d = client.get("/api/calendar/sessions", params={"count": 5}).json()
    assert d["count"] == 5
    today = client.get("/api/calendar/today").json()["today"]
    assert all(s["date"] > today for s in d["sessions"])
    assert all(s["is_session"] for s in d["sessions"])


def test_sessions_rejects_a_backwards_range(client):
    r = client.get("/api/calendar/sessions",
                   params={"start": "2026-12-21", "end": "2026-11-21"})
    assert r.status_code == 422


def test_sessions_rejects_a_silly_span(client):
    r = client.get("/api/calendar/sessions",
                   params={"start": "2000-01-01", "end": "2026-01-01"})
    assert r.status_code == 422


def test_sessions_rejects_a_bad_date(client):
    assert client.get("/api/calendar/sessions",
                      params={"start": "not-a-date"}).status_code == 422


# ---------------------------------------------------------------------------
# /api/calendar/holidays
# ---------------------------------------------------------------------------

def test_holidays_list(client):
    d = client.get("/api/calendar/holidays").json()
    assert d["ok"] is True and d["count"] > 100
    row = d["items"][0]
    for key in ("date", "date_fa", "jalali", "weekday_fa", "name"):
        assert key in row
    assert not any("0" <= ch <= "9" for ch in row["date_fa"])


def test_holidays_can_be_filtered_by_jalali_year(client):
    d = client.get("/api/calendar/holidays", params={"year": 1404}).json()
    assert d["ok"] is True
    assert all(row["jalali"].startswith("1404-") for row in d["items"])


def test_holidays_include_nowruz(client):
    d = client.get("/api/calendar/holidays", params={"year": 1405, "limit": 2000}).json()
    names = {row["name"] for row in d["items"]}
    assert "نوروز" in names


# ---------------------------------------------------------------------------
# /api/calendar/audit
# ---------------------------------------------------------------------------

def test_audit_publishes_both_kinds_of_error(client):
    d = client.get("/api/calendar/audit").json()
    assert d["ok"] is True
    s = d["summary"]
    assert s["sessions"] > 0
    assert "closed_unexplained" in s and "open_on_holiday" in s
    assert "suspect_data_gaps" in s
    assert d["notice"]


def test_audit_degrades_without_the_observed_file(monkeypatch):
    monkeypatch.setattr(C, "OBSERVED_FILE", Path("/nonexistent/x.json"))
    C.observed.cache_clear()
    try:
        d = TestClient(api.app).get("/api/calendar/audit").json()
        assert d["ok"] is False and d["degraded"] is True
    finally:
        C.observed.cache_clear()


# ---------------------------------------------------------------------------
# The market-status contract
# ---------------------------------------------------------------------------

def test_market_status_answers_only_open_or_closed():
    """Callers branch on two strings; `pre_open` must not leak out of here."""
    from live.api import _market_status

    for hour in (3, 5, 6, 9, 12):
        got = _market_status(datetime(2026, 12, 9, hour, 0, tzinfo=UTC))
        assert got in {"open", "closed"}, got


def test_market_status_is_closed_on_a_holiday():
    """2026-03-21 was Nowruz; the old weekday-only check called it open."""
    from live.api import _market_status

    assert _market_status(datetime(2026, 3, 21, 6, 30, tzinfo=UTC)) == "closed"


def test_market_status_still_handles_the_weekend():
    from live.api import _market_status

    assert _market_status(datetime(2026, 12, 3, 6, 30, tzinfo=UTC)) == "closed"  # Thu
    assert _market_status(datetime(2026, 12, 4, 6, 30, tzinfo=UTC)) == "closed"  # Fri


def test_market_status_open_on_an_ordinary_weekday():
    from live.api import _market_status

    assert _market_status(datetime(2026, 12, 9, 6, 30, tzinfo=UTC)) == "open"
