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

import re
import sys
from datetime import UTC, date, datetime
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
    # A product response carries what the UI shows, not the model's internals.
    assert all(set(s) == {"date", "date_fa", "weekday_fa"} for s in d["sessions"])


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


# ---------------------------------------------------------------------------
# /api/calendar/upcoming -- "is anything coming up?"
# ---------------------------------------------------------------------------

def test_upcoming_is_ordered_and_in_the_future(client):
    d = client.get("/api/calendar/upcoming").json()
    assert d["ok"] is True
    dates = [row["date"] for row in d["items"]]
    assert dates == sorted(dates)
    today = client.get("/api/calendar/today").json()["today"]
    assert all(row["date"] >= today for row in d["items"])
    assert all(row["in_days"] >= 0 for row in d["items"])


def test_upcoming_marks_lunar_vs_solar(client):
    d = client.get("/api/calendar/upcoming", params={"days": 400, "limit": 50}).json()
    kinds = {row["kind"] for row in d["items"]}
    assert kinds <= {"lunar", "solar"}
    assert "lunar" in kinds, "a 400-day horizon must contain a moving holiday"


def test_upcoming_respects_limit(client):
    d = client.get("/api/calendar/upcoming", params={"days": 730, "limit": 2}).json()
    assert len(d["items"]) <= 2


# ---------------------------------------------------------------------------
# /api/calendar/plan -- the session-horizon bridge
# ---------------------------------------------------------------------------

def test_plan_ends_horizon_sessions_later(client):
    from live import calendar_ir as C

    cal = C.get_calendar()
    d = client.get("/api/calendar/plan", params={"horizon": 10, "start": "2026-12-12"}).json()
    assert d["ok"] is True
    start = date.fromisoformat(d["start"])
    end = date.fromisoformat(d["end"])
    assert cal.is_session(start) and cal.is_session(end)
    # Exactly `horizon` sessions from start to end, inclusive of start.
    assert len(cal.sessions_between(start, end)) == 10


def test_plan_calendar_days_exceed_sessions(client):
    """Ten sessions never fit in ten calendar days — weekends intervene."""
    d = client.get("/api/calendar/plan", params={"horizon": 10, "start": "2026-12-12"}).json()
    assert d["calendar_days"] > 10


def test_plan_horizon_changes_the_end_date(client):
    short = client.get("/api/calendar/plan", params={"horizon": 3, "start": "2026-12-12"}).json()
    long = client.get("/api/calendar/plan", params={"horizon": 20, "start": "2026-12-12"}).json()
    assert short["end"] < long["end"]


def test_plan_lists_only_holidays_inside_the_window(client):
    d = client.get("/api/calendar/plan", params={"horizon": 20, "start": "2026-12-12"}).json()
    from live import calendar_ir as C

    table = C.all_holidays()
    start = date.fromisoformat(d["start"])
    end = date.fromisoformat(d["end"])
    expected = sorted(x for x in table if start < x <= end)
    # The payload carries Persian labels, so compare by count.
    assert len(d["holidays"]) == len(expected)


def test_plan_after_the_bell_starts_next_session():
    """A window cannot start on a session that already printed."""
    from unittest.mock import patch

    late = datetime(2026, 12, 12, 15, 0, tzinfo=C.TEHRAN)   # 15:00, after 12:30
    with patch("live.api_features.datetime") as fake:
        fake.now.return_value = late
        d = TestClient(api.app).get("/api/calendar/plan", params={"horizon": 3}).json()
    assert d["ok"] is True
    assert d["starts_today"] is False
    assert d["start"] > "2026-12-12"


def test_plan_rejects_a_bad_date(client):
    assert client.get("/api/calendar/plan",
                      params={"start": "1405-09-21"}).status_code == 422


def test_plan_clamps_a_silly_horizon(client):
    d = client.get("/api/calendar/plan", params={"horizon": 100000}).json()
    assert d["ok"] is True
    assert d["horizon"] <= 250


def test_jalali_input_is_rejected_not_silently_reinterpreted(client):
    """`date.fromisoformat("1405-09-21")` is a valid year-1405 CE date.

    A user typing a Jalali date by habit must get an error, not a result six
    centuries out of range.
    """
    for route, params in (
        ("/api/calendar/plan", {"start": "1405-09-21"}),
        ("/api/calendar/sessions", {"start": "1405-01-01", "end": "1405-12-29"}),
    ):
        r = client.get(route, params=params)
        assert r.status_code == 422, f"{route} accepted a Jalali date"
        assert "میلادی" in r.json()["detail"]


def test_ui_legend_matches_the_reasons_the_grid_emits():
    """A legend that names a colour the grid never uses (or misses one it does)
    is a UI bug a user sees immediately. Pin the two together."""
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "live" / "static" / "app.js").read_text(encoding="utf-8")
    legend = set(re.findall(r'cal-key (\w+)"', html))
    # The classes calCellClass() can return.
    emitted = set(re.findall(r"return '(?:cal-day|session) (\w+)'", js))
    emitted |= set(re.findall(r"'cal-day (\w+)'", js))
    emitted.discard("empty")          # placeholder cells, never coloured
    assert legend == emitted, f"legend {legend} != grid {emitted}"


def test_calendar_tab_is_reachable_from_the_nav():
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    assert '<button data-view="calendar">' in html
    assert 'id="section-calendar"' in html
    assert "if (name === 'calendar') loadCalendarView();" in (
        ROOT / "live" / "static" / "app.js").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# /api/capital-actions
# ---------------------------------------------------------------------------

def test_capital_actions_route_is_registered(client):
    paths = set(api.app.openapi()["paths"])
    assert "/api/capital-actions" in paths
    assert "/api/capital-actions/{symbol}" in paths


def test_capital_actions_separates_splits_from_unknowns(client):
    d = client.get("/api/capital-actions", params={"limit": 3}).json()
    assert d["ok"] is True
    assert d["counts"]["splits"] >= 1
    assert all(row["kind"] == "split" for row in d["items"])
    assert all(row["kind"] == "unexplained" for row in d["unexplained"])
    # A fraction that fits anything is not evidence; every split carries one.
    assert all(row["fraction"] for row in d["items"])


def test_capital_action_labels_are_persian(client):
    d = client.get("/api/capital-actions", params={"limit": 1}).json()
    label = d["items"][0]["label_fa"]
    assert label.startswith("افزایش سرمایه")
    assert not any("0" <= ch <= "9" for ch in label)


def test_one_symbol_reports_whether_it_is_comparable(client):
    d = client.get("/api/capital-actions/فملی").json()
    assert d["ok"] is True
    assert d["comparable"] is False, "فملی has six detected increases"
    assert len(d["splits"]) == 6
    assert all(s["session"] for s in d["splits"])


def test_one_symbol_with_no_split_is_marked_comparable(client):
    d = client.get("/api/capital-actions/عیار").json()
    assert d["ok"] is True
    assert d["comparable"] is (len(d["splits"]) == 0)


def test_unknown_symbol_is_refused(client):
    r = client.get("/api/capital-actions/نمادناموجود")
    assert r.status_code in (404, 422)


def test_audit_publishes_jalali_labelled_exceptions(client):
    d = client.get("/api/calendar/audit").json()
    assert d["ok"] is True
    fa = d["unexplained_closures_fa"]
    assert isinstance(fa, list)
    for row in fa:
        assert set(row) == {"date", "date_fa"}
        assert row["date_fa"]
    opens = d["open_on_holiday_fa"]
    assert isinstance(opens, list)
    for row in opens:
        assert set(row) == {"date", "date_fa", "note"}
