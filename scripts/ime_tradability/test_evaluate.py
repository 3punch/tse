"""Tests that decide whether the estimator can be trusted at all.

Three of these are the ones that matter:

  * planted edge   — a fund with a genuinely mean-reverting, *tradeable* premium
                     must be detected. If this fails, the pipeline is blind.
  * stale reversion — a fund whose apparent reversion is only a stale print
                     catching up must NOT be detected once fill days are
                     required. If this fails, the pipeline reports artefacts.
  * lag sweep      — moving the reference one session into the future must not be
                     what creates the result.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from scripts.ime_tradability.evaluate import (COST_BASE, collect_trades,
                                              date_clustered)
from scripts.ime_tradability.premium import build_premium


def _panel(fund_close: np.ndarray, gold: np.ndarray,
           premium: np.ndarray, primary: np.ndarray,
           fill: np.ndarray, name: str = "f") -> dict[str, pd.DataFrame]:
    idx = pd.date_range("2026-01-03", periods=len(fund_close), freq="D")
    g = pd.DataFrame({
        "date": idx,
        "close": fund_close,
        "gerami": gold,
        "premium": premium,
        "segment": 0,
        "primary": primary,
        "fill_day": fill,
    })
    return {name: g}


def _ar1(n: int, phi: float, sigma: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    p = np.zeros(n)
    for t in range(1, n):
        p[t] = phi * p[t - 1] + rng.normal(0, sigma)
    return p


def _random_walk(n: int, sigma: float, seed: int, start: float = 1000.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(rng.normal(0, sigma, n)))


def test_planted_edge_is_detected():
    """A real AR(1) premium in the price must produce a positive net edge."""
    n = 700
    gold = np.full(n, 1000.0)                     # flat gold isolates the mechanism
    p = _ar1(n, phi=0.6, sigma=0.02, seed=11)
    close = gold * (1.0 + p)

    premium = build_premium(pd.Series(close), pd.Series(gold)).to_numpy()
    primary = np.ones(n, bool)
    fill = np.ones(n, bool)
    panel = _panel(close, gold, premium, primary, fill)

    tr = collect_trades(panel, thresh=0.02, variant="primary")
    assert len(tr) >= 20, f"only {len(tr)} trades on a planted panel — pipeline is not finding them"

    net = tr["excess"].to_numpy() - COST_BASE
    st = date_clustered(net, tr["entry_date"].to_numpy())
    assert st["mean"] > COST_BASE, \
        f"planted edge not detected: mean net {st['mean']:.4%} vs cost {COST_BASE:.4%}"


def test_stale_reversion_is_not_detected_when_fills_are_required():
    """A premium that only 'reverts' because a stale print catches up must vanish."""
    n = 700
    gold = _random_walk(n, sigma=0.01, seed=5)
    true_close = gold.copy()                      # no real premium at all

    # 85% of days print, the rest carry the previous print forward
    rng = np.random.default_rng(9)
    traded = rng.random(n) < 0.85
    traded[0] = True
    printed = np.empty(n)
    printed[0] = true_close[0]
    for t in range(1, n):
        printed[t] = true_close[t] if traded[t] else printed[t - 1]

    premium = build_premium(pd.Series(printed), pd.Series(gold)).to_numpy()
    primary = np.ones(n, bool)                    # 85% > 80% so the rule passes

    # (a) ignoring fills, the stale print manufactures an edge
    panel_naive = _panel(printed, gold, premium, primary, np.ones(n, bool))
    tr_naive = collect_trades(panel_naive, thresh=0.02, variant="primary")

    # (b) requiring both fill days to have traded removes it
    panel_strict = _panel(printed, gold, premium, primary, traded)
    tr_strict = collect_trades(panel_strict, thresh=0.02, variant="sensitivity")

    assert len(tr_strict) > 0, "the strict variant produced no trades; test is vacuous"
    net_strict = tr_strict["excess"].to_numpy() - COST_BASE
    st = date_clustered(net_strict, tr_strict["entry_date"].to_numpy())

    assert st["mean"] < COST_BASE, (
        f"stale-print reversion survived the fill filter: mean net {st['mean']:.4%}. "
        f"That means the 'edge' is a print artefact, not a trade.")
    if len(tr_naive) > 0:
        net_naive = tr_naive["excess"].to_numpy() - COST_BASE
        assert net_naive.mean() >= st["mean"] - 0.01, \
            "the fill filter should reduce the apparent edge, not increase it"


def test_shuffled_signals_give_no_edge():
    """Randomising the signal must leave mean net near minus cost."""
    n = 700
    gold = np.full(n, 1000.0)
    p = _ar1(n, phi=0.6, sigma=0.02, seed=13)
    close = gold * (1.0 + p)
    premium = build_premium(pd.Series(close), pd.Series(gold)).to_numpy()

    rng = np.random.default_rng(21)
    means = []
    for _ in range(15):
        sh = rng.permutation(premium)
        panel = _panel(close, gold, sh, np.ones(n, bool), np.ones(n, bool))
        tr = collect_trades(panel, thresh=0.02, variant="primary")
        if len(tr) < 5:
            continue
        means.append((tr["excess"].to_numpy() - COST_BASE).mean())

    assert means, "no shuffled run produced trades"
    med = float(np.median(means))
    assert med < 0, f"shuffled signals produced a positive median edge ({med:.4%})"
    assert med > -5 * COST_BASE, f"shuffled median {med:.4%} is implausibly negative"


def test_future_reference_changes_past_premium():
    """With ref_lag=-1 the premium at t must depend on t+1 — that is the leak."""
    idx = pd.date_range("2026-01-03", periods=120, freq="D")
    close = pd.Series(np.linspace(100, 110, 120), index=idx)
    ref = pd.Series(np.linspace(50, 55, 120), index=idx)

    a = build_premium(close, ref, ref_lag=-1)
    ref2 = ref.copy()
    ref2.iloc[70] *= 1.10                       # perturb only t+1 relative to t=69
    b = build_premium(close, ref2, ref_lag=-1)

    assert not np.allclose(a.iloc[69], b.iloc[69]), \
        "ref_lag=-1 did not propagate future information; the sweep would be meaningless"

    # and with the locked lag the same perturbation must NOT reach the past
    c = build_premium(close, ref, ref_lag=1)
    d = build_premium(close, ref2, ref_lag=1)
    assert np.allclose(c.iloc[:70].to_numpy(), d.iloc[:70].to_numpy(), equal_nan=True), \
        "ref_lag=1 leaked future information into the past"


def test_date_clustered_matches_iid_when_one_trade_per_day():
    rng = np.random.default_rng(4)
    x = rng.normal(0.01, 0.02, 200)
    clusters = pd.date_range("2026-01-01", periods=200, freq="D")
    st = date_clustered(x, clusters.to_numpy())
    iid = x.std(ddof=1) / np.sqrt(len(x))
    assert st["se"] == pytest.approx(iid, rel=0.05), \
        "with one trade per cluster the clustered SE should equal the iid SE"


def test_date_clustered_widens_within_day_correlation():
    """Positive within-day correlation must inflate the SE, not shrink it."""
    rng = np.random.default_rng(6)
    base = rng.normal(0.01, 0.02, 60)
    x = np.repeat(base, 5) + rng.normal(0, 1e-6, 300)
    clusters = np.repeat(np.arange(60), 5)
    st = date_clustered(x, clusters)
    iid = x.std(ddof=1) / np.sqrt(len(x))
    assert st["se"] > 1.5 * iid, \
        f"clustered SE {st['se']:.5f} did not widen against iid {iid:.5f}"
