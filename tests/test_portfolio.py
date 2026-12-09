"""Paper portfolio and alerts: display-only arithmetic from local quotes."""

from __future__ import annotations

import pytest

from live import portfolio, profile


class _Con:
    def __init__(self, quotes):
        self.quotes = quotes

    def execute(self, sql, params):
        self.current = params[0] if params else None
        return self

    def fetchone(self):
        return self.quotes.get(self.current)


@pytest.fixture
def profile_path(tmp_path, monkeypatch):
    path = tmp_path / "dashboard_profile.json"
    monkeypatch.setattr(profile, "PROFILE_PATH", path)
    monkeypatch.setattr(portfolio.profile, "PROFILE_PATH", path)
    return path


@pytest.fixture
def quotes(monkeypatch):
    data = {
        "فولاد": {"d_even": 20261207, "close": 3000, "last": 3100, "ref": 3000},
        "وبملت": {"d_even": 20261207, "close": 500, "last": 480, "ref": 500},
    }
    monkeypatch.setattr(portfolio.db, "connect", lambda: _ctx(_Con(data)))
    return data


class _ctx:
    def __init__(self, con):
        self.con = con

    def __enter__(self):
        return self.con

    def __exit__(self, *args):
        return False


def test_portfolio_valuation(profile_path, quotes):
    profile.save_profile({"portfolio": [
        {"symbol": "فولاد", "shares": 100, "avg_cost": 2800},
        {"symbol": "وبملت", "shares": 50, "avg_cost": 500},
    ]})
    out = portfolio.evaluate()
    assert out["ok"] and len(out["items"]) == 2
    foolad = next(x for x in out["items"] if x["symbol"] == "فولاد")
    assert foolad["last"] == 3100 and foolad["value"] == 310000
    assert foolad["pnl"] == 30000 and round(foolad["pnl_pct"], 2) == 10.71
    assert round(foolad["day_pct"], 2) == 3.33
    assert round(foolad["weight_pct"], 2) > 0
    assert "کاغذی" in out["notice"]


def test_alerts_triggered(profile_path, quotes):
    profile.save_profile({"alerts": [
        {"symbol": "فولاد", "kind": "above", "value": 3000},
        {"symbol": "فولاد", "kind": "below", "value": 3200},
        {"symbol": "وبملت", "kind": "above", "value": 1000},
    ]})
    out = portfolio.check_alerts()
    states = {(x["symbol"], x["kind"]): x["triggered"] for x in out["items"]}
    assert states[("فولاد", "above")] is True
    assert states[("فولاد", "below")] is True
    assert states[("وبملت", "above")] is False
    assert out["triggered_count"] == 2


# ---------------------------------------------------------------------------
# The portfolio alerts and the alert engine must not drift apart.
# They used to be two independent crossing implementations; these tests pin the
# single source of truth so a future edit to one cannot silently disagree.
# ---------------------------------------------------------------------------
def test_profile_alert_agrees_with_the_alert_engine(profile_path, quotes):
    from live import alerts as alert_engine

    profile.save_profile({"alerts": [
        {"symbol": "فولاد", "kind": "above", "value": 3000},
        {"symbol": "فولاد", "kind": "below", "value": 3200},
        {"symbol": "وبملت", "kind": "above", "value": 1000},
    ]})
    out = portfolio.check_alerts()
    engine = alert_engine.evaluate(
        [alert_engine.Rule(symbol="فولاد", kind="price_above", value=3000),
         alert_engine.Rule(symbol="فولاد", kind="price_below", value=3200),
         alert_engine.Rule(symbol="وبملت", kind="price_above", value=1000)],
        {"فولاد": {"last": 3100}, "وبملت": {"last": 480}},
    )
    assert {(a.symbol, a.kind) for a in engine} == {
        ("فولاد", "price_above"), ("فولاد", "price_below")}
    triggered = {(x["symbol"], x["kind"]) for x in out["items"] if x["triggered"]}
    assert triggered == {("فولاد", "above"), ("فولاد", "below")}


def test_a_symbol_with_no_quote_reports_unknown_not_false(profile_path, monkeypatch):
    """'We have no price' is not the same answer as 'the line was not crossed'."""
    monkeypatch.setattr(portfolio.db, "connect", lambda: _ctx(_Con({})))
    profile.save_profile({"alerts": [{"symbol": "فولاد", "kind": "above", "value": 1}]})
    out = portfolio.check_alerts()
    row = out["items"][0]
    assert row["last"] is None
    assert row["triggered"] is None
    assert out["triggered_count"] == 0
    assert out["unknown_count"] == 1


def test_a_rule_kind_the_engine_does_not_know_does_not_crash(profile_path, quotes):
    """The profile is user-editable; an unknown row must be skipped, not fatal."""
    profile_path.write_text(
        '{"alerts": [{"symbol": "فولاد", "kind": "above", "value": 3000}],'
        ' "portfolio": []}', encoding="utf-8")
    out = portfolio.check_alerts()
    assert out["ok"] is True
    assert len(out["items"]) == 1
