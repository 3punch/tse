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
