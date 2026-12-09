"""Tests for the fixed-window strategy league (live/benchmark.py).

Most tests use a synthetic panel so they stay hermetic. Two integration tests
use the real local data on purpose:

  * the frozen preset MUST reproduce the pre-registered R0 control;
  * the API must reject bad windows/params with 400 instead of a stack trace.

Run: pytest tests/test_benchmark.py -q
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from live import benchmark


# ---------------------------------------------------------------------------
# Synthetic data shaped exactly like the real panel
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def toy():
    rng = np.random.default_rng(11)
    dates = pd.bdate_range("2023-01-02", periods=600)
    syms = ["A", "B", "C"]
    rows = []
    for j, sym in enumerate(syms):
        close = 100.0 * np.cumprod(
            1 + rng.normal(0.0004 + 0.0002 * j, 0.012, len(dates)))
        for i, d in enumerate(dates):
            op = close[i - 1] if i else close[i]
            rows.append({
                "session_date": d, "symbol": sym,
                "open": float(op), "high": float(max(op, close[i]) * 1.01),
                "low": float(min(op, close[i]) * 0.99),
                "close": float(close[i]),
                "range_pct": 0.02,
                "ret_cc": float(close[i] / close[i - 1] - 1) if i else 0.0,
                "open_locked_up": False,
            })
    panel = pd.DataFrame(rows)

    gold = pd.Series(
        10000.0 * np.cumprod(1 + rng.normal(0.0012, 0.004, len(dates))),
        index=dates)

    proba_rows = []
    for i, d in enumerate(dates):
        for sym in syms:
            proba_rows.append({"session_date": d, "symbol": sym,
                               "proba": float(rng.uniform(0.1, 0.7))})
    proba = pd.DataFrame(proba_rows)
    return panel, gold, proba


def run_toy(toy, **kw):
    p, g, q = toy
    base = dict(window="all", cost_rt=0.0125,
                rebalance_sessions=10, sleeve=0.30,
                gate_min_rows=10, curve_points=30)
    base.update(kw)
    return benchmark.compute(p, g, q, **base)


# ---------------------------------------------------------------------------
# 1. The baseline must be flat by construction
# ---------------------------------------------------------------------------
def test_gold_arm_is_exactly_flat(toy):
    r = run_toy(toy)
    assert r["baseline_id"] == "gold"
    g = next(a for a in r["arms"] if a["id"] == "gold")
    assert g["terminal_gold_wealth"] == pytest.approx(1.0, abs=1e-9)
    assert g["cagr_vs_gold"] == pytest.approx(0.0, abs=1e-9)
    assert g["max_drawdown"] == pytest.approx(0.0, abs=1e-9)
    assert g["trades"] == 0
    assert all(pt["w"] == pytest.approx(1.0) for pt in g["curve"])


# ---------------------------------------------------------------------------
# 2. Shape, finiteness, and JSON safety
# ---------------------------------------------------------------------------
def test_all_arms_have_complete_finite_metrics(toy):
    r = run_toy(toy)
    assert len(r["arms"]) == 4
    assert [a["id"] for a in r["arms"]] == [
        "gold", "equal_weight", "momentum_top1", "h3_top1"]
    required = {"terminal_gold_wealth", "cagr_vs_gold", "max_drawdown",
                "hit_rate", "trades", "switches_per_year", "cost_paid",
                "per_year", "curve", "plain", "rule", "status"}
    lengths = set()
    for a in r["arms"]:
        assert required <= set(a), a["id"]
        assert a["plain"] and a["rule"]
        for k in ("terminal_gold_wealth", "cagr_vs_gold", "max_drawdown",
                  "hit_rate", "cost_paid"):
            assert math.isfinite(a[k]), (a["id"], k)
        assert a["terminal_gold_wealth"] > 0
        assert 0 <= a["hit_rate"] <= 1
        lengths.add(len(a["curve"]))
    assert len(lengths) == 1, "all equity curves must share the x axis"
    json.dumps(r, ensure_ascii=False, allow_nan=False)     # strict JSON


def test_disclosure_and_sources_are_present(toy):
    r = run_toy(toy)
    assert len(r["disclosure"]) >= 6
    assert r["context"]["expected_max_sharpe_by_chance"] < r["context"]["gold_sharpe"]
    assert "verdict" in r and "any_beat_gold" in r["verdict"]
    assert isinstance(r["sources"], list)


# ---------------------------------------------------------------------------
# 3. Costs must make things worse, not better
# ---------------------------------------------------------------------------
def test_higher_cost_never_improves_any_arm(toy):
    cheap = run_toy(toy, cost_rt=0.0)
    dear = run_toy(toy, cost_rt=0.026)
    for a, b in zip(cheap["arms"], dear["arms"]):
        assert b["terminal_gold_wealth"] <= a["terminal_gold_wealth"] + 1e-9, a["id"]
    # at least one arm actually traded, otherwise the test is vacuous
    assert any(a["trades"] > 0 for a in cheap["arms"])


def test_larger_sleeve_increases_cost_paid(toy):
    small = run_toy(toy, sleeve=0.10)
    big = run_toy(toy, sleeve=1.00)
    m_small = next(a for a in small["arms"] if a["id"] == "momentum_top1")
    m_big = next(a for a in big["arms"] if a["id"] == "momentum_top1")
    assert m_big["cost_paid"] > m_small["cost_paid"]


# ---------------------------------------------------------------------------
# 4. Window slicing and input validation
# ---------------------------------------------------------------------------
def test_window_slices_to_last_n_sessions(toy):
    full = run_toy(toy)
    one = run_toy(toy, window="1y")
    assert full["window"]["sessions"] == 600
    assert one["window"]["sessions"] == benchmark.WINDOWS["1y"]["sessions"]
    assert one["window"]["end"] == full["window"]["end"]
    assert one["window"]["start"] > full["window"]["start"]


def test_bad_inputs_raise_instead_of_silent_nonsense(toy):
    p, g, q = toy
    with pytest.raises(ValueError):
        benchmark.compute(p, g, q, window="nope")
    with pytest.raises(ValueError):
        benchmark.compute(p, g, q, sleeve=1.4)
    with pytest.raises(ValueError):
        benchmark.compute(p, g, q, cost_rt=-0.01)
    with pytest.raises(ValueError):
        benchmark.run(window="nope")
    with pytest.raises(ValueError):
        benchmark.sensitivity(param="nope")


# ---------------------------------------------------------------------------
# 5. Sensitivity metadata + real integration
# ---------------------------------------------------------------------------
def test_sensitivity_specs_are_complete():
    for key, spec in benchmark.SENSITIVITY.items():
        assert {"label", "unit", "grid", "plain", "low", "high"} <= set(spec)
        assert len(spec["grid"]) >= 4
        assert spec["grid"] == sorted(spec["grid"])


@pytest.mark.realdata
def test_sensitivity_holds_everything_else_fixed():
    s = benchmark.sensitivity("sleeve", "1y", "frozen")
    assert s["param"] == "sleeve"
    assert len(s["points"]) == len(benchmark.SENSITIVITY["sleeve"]["grid"])
    for pt in s["points"]:
        assert len(pt["arms"]) == 4
        for a in pt["arms"]:
            assert math.isfinite(a["cagr_vs_gold"])
    assert all(d["delta"] == pytest.approx(d["to"] - d["from"], abs=1e-6)
               for d in s["deltas"])
    json.dumps(s, ensure_ascii=False, allow_nan=False)


# ---------------------------------------------------------------------------
# 6. The frozen replay must reproduce the pre-registered control
# ---------------------------------------------------------------------------
@pytest.mark.realdata
def test_frozen_preset_reproduces_preregistered_control():
    r = benchmark.run("all", "frozen")
    v = r["validation"]
    assert v["available"]
    assert v["comparable"]
    assert v["matches"], (
        f"replay {v['replay_cagr_vs_gold']:.4f} vs "
        f"R0 {v['reference_cagr_vs_gold']:.4f}")
    assert v["abs_diff"] < 0.02
    assert r["params"]["preset"] == "frozen"
    assert r["params"]["sleeve"] == 1.0
    assert r["params"]["rebalance_sessions"] == 3


@pytest.mark.realdata
def test_settings_preset_is_not_claimed_comparable():
    r = benchmark.run("all", "settings")
    assert r["validation"]["available"]
    assert not r["validation"]["comparable"]
    assert "معنا ندارد" in r["validation"]["note"]


# ---------------------------------------------------------------------------
# 7. HTTP surface
#
# The old fixture was `with TestClient(app)`, which runs the real `lifespan`:
# db.init() on live/paper.db, history.backfill(), symbols.rebuild() and a
# daemon engine.loop -> tsetmc.snapshot(). Two of the three tests below only
# need a status code or a static payload, so none of that startup belongs here.
# Starlette runs lifespan only inside `TestClient.__enter__`, so a client built
# without `with` serves requests through the real app with no startup work.
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from live import db, engine, strategies
    from live.api import app
    from live.sources import tsetmc

    tmp = tmp_path_factory.mktemp("benchmark_api")
    db_path = tmp / "paper.db"
    db.init(db_path)
    settings_path = tmp / "user_settings.json"

    mp = pytest.MonkeyPatch()
    real_connect, real_session = db.connect, db.session
    # db.init/connect/session bind their DB_PATH default at import time, so the
    # module functions must be patched; changing the constant alone does nothing.
    mp.setattr(db, "init", lambda *a, **k: None)
    mp.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    mp.setattr(db, "session", lambda *a, **k: real_session(db_path))
    mp.setattr(strategies, "SETTINGS_PATH", settings_path)

    calls: dict[str, list] = {"market": [], "engine": []}

    def _no_market(*a, **k):
        calls["market"].append((a, k))
        raise AssertionError("test isolation breached: live market access")

    mp.setattr(tsetmc, "snapshot", _no_market)
    mp.setattr(engine, "loop", lambda *a, **k: calls["engine"].append((a, k)))
    try:
        yield TestClient(app)      # no `with`: the real lifespan must not run
    finally:
        mp.undo()

    assert calls["engine"] == [], "engine.loop was started by the test suite"
    assert calls["market"] == [], "a live market-data call was attempted"


@pytest.mark.realdata
def test_new_endpoints_ok(client):
    for p in ("/api/benchmark", "/api/sensitivity",
              "/api/explain", "/api/advisor"):
        assert client.get(p).status_code == 200, p


def test_invalid_queries_return_400(client):
    assert client.get("/api/benchmark?window=nope").status_code == 400
    assert client.get("/api/sensitivity?param=nope").status_code == 400


def test_config_and_strategies_carry_plain_language(client):
    tunables = client.get("/api/config").json()["tunables"]
    assert tunables
    for k, t in tunables.items():
        ex = t.get("explain") or {}
        assert {"title", "plain", "low", "high", "measured",
                "risk", "example"} <= set(ex), k
    strategies = client.get("/api/strategies").json()["strategies"]
    assert all(s.get("plain") for s in strategies)


# ---------------------------------------------------------------------------
# 8. Idea 1 -- cross-sectional market state (opt-in research arm)
# ---------------------------------------------------------------------------
def test_market_state_arm_is_additive_and_honest(toy):
    base = run_toy(toy)
    xs = run_toy(toy, market_state=True)
    assert len(base["arms"]) == 4
    assert len(xs["arms"]) == 5
    assert base["arms"] == xs["arms"][:4]          # default league untouched
    arm = xs["arms"][-1]
    assert arm["id"] == "xs_momentum"
    assert arm["status"] == "research"
    assert arm["verdict"] == "UNVALIDATED"
    assert xs["params"]["market_state"] is True
    assert any("UNVALIDATED" in d for d in xs["disclosure"])
    json.dumps(xs, ensure_ascii=False, allow_nan=False)


def test_market_state_decisions_are_from_the_same_session(toy):
    panel, _, _ = toy
    close_wide = panel.pivot(index="session_date", columns="symbol",
                             values="close")
    idx = [0, 10, 20, 30]
    base = benchmark._momentum_decisions(close_wide, idx)
    xs = benchmark._momentum_decisions(close_wide, idx, market_state=True)
    assert set(base) == set(xs) == set(idx)
    assert all(v in set(close_wide.columns) or v is None for v in xs.values())


# ---------------------------------------------------------------------------
# 9. Idea from the literature: buy/hold band (partial adjustment)
# ---------------------------------------------------------------------------
def test_hysteresis_arm_is_additive_and_honest(toy):
    base = run_toy(toy)
    h = run_toy(toy, hysteresis=True)
    assert len(base["arms"]) == 4
    assert len(h["arms"]) == 5
    assert base["arms"] == h["arms"][:4]
    arm = h["arms"][-1]
    assert arm["id"] == "hysteresis_top1"
    assert arm["status"] == "research"
    assert arm["verdict"] == "UNVALIDATED"
    assert h["params"]["hysteresis"] is True
    assert h["params"]["hysteresis_top_k"] == 5
    assert any("باند نگهداری" in d for d in h["disclosure"])
    json.dumps(h, ensure_ascii=False, allow_nan=False)


def test_hysteresis_holds_the_incumbent_when_margin_allows(toy):
    panel, _, _ = toy
    close_wide = panel.pivot(index="session_date", columns="symbol",
                             values="close")
    idx = [10, 20, 30, 40]
    h = benchmark._hysteresis_decisions(
        close_wide, idx, keep_top_k=20, switch_margin=1.0)
    assert set(h) == set(idx)
    assert len(set(h.values())) == 1              # never switched


def test_hysteresis_rejects_bad_parameters(toy):
    with pytest.raises(ValueError):
        run_toy(toy, hysteresis=True, hysteresis_top_k=0)
    with pytest.raises(ValueError):
        run_toy(toy, hysteresis=True, hysteresis_margin=1.5)
