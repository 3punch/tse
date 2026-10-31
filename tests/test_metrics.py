"""P0.6 known-answer metric tests — BLUEPRINT.md §8.10."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsegold import metrics as mt


def equity_from_wealth(wealth, start="2025-01-04"):
    d = pd.bdate_range(start, periods=len(wealth))
    return pd.DataFrame({"session_date": [x.date() for x in d],
                         "wealth_gold": wealth,
                         "wealth_rial": np.asarray(wealth) * 1000.0,
                         "cost_cum": 0.0,
                         "turnover_oneway": 0.0,
                         "n_stuck": 0})


def test_zero_excess_gives_zero_ir_and_half_hit_rate():
    rng = np.random.default_rng(0)
    rel = rng.normal(0.0, 0.01, 400)
    rel = rel - rel.mean()  # exactly zero excess
    assert mt.information_ratio(rel, 250) == pytest.approx(0.0, abs=1e-12)
    assert 0.2 < mt.rolling_hit_rate(rel, 120) < 0.8


def test_constant_positive_excess_has_full_hit_rate_and_no_drawdown():
    rel = np.full(300, 0.001)
    assert mt.rolling_hit_rate(rel, 120) == pytest.approx(1.0)
    wealth = np.exp(np.cumsum(rel))
    assert mt.max_rel_drawdown(wealth) == pytest.approx(0.0, abs=1e-12)
    assert mt.time_under_water(wealth) == pytest.approx(0.0, abs=1e-12)


def test_max_drawdown_known_answer():
    wealth = np.array([1.0, 1.2, 0.9, 1.0, 0.6, 1.1])
    assert mt.max_rel_drawdown(wealth) == pytest.approx(0.5, abs=1e-12)


def test_bootstrap_ci_covers_the_mean_most_of_the_time():
    rng = np.random.default_rng(1)
    covered = 0
    reps = 120
    for _ in range(reps):
        rel = rng.normal(0.0004, 0.01, 250)
        lo, hi = mt.stationary_bootstrap_ci(rel, level=0.90, n_resamples=300, seed=7)
        covered += lo <= rel.mean() <= hi
    assert covered / reps >= 0.85


def test_bootstrap_is_deterministic_given_the_seed():
    rel = np.random.default_rng(3).normal(0, 0.01, 200)
    a = mt.stationary_bootstrap_ci(rel, n_resamples=200, seed=11)
    b = mt.stationary_bootstrap_ci(rel, n_resamples=200, seed=11)
    assert a == b


def test_dsr_falls_as_the_number_of_trials_grows():
    sr, T = 0.05, 500
    d1 = mt.deflated_sharpe(sr, n_trials=2, T=T, skew=0.0, kurt=3.0, trial_sr_var=0.0025)
    d2 = mt.deflated_sharpe(sr, n_trials=100, T=T, skew=0.0, kurt=3.0, trial_sr_var=0.0025)
    assert d1 > d2
    assert 0.0 <= d2 <= 1.0


def test_pbo_near_half_for_pure_noise():
    # PBO converges to ~0.5 only with enough configurations; 16 names is too
    # few because one lucky config dominates the 70 overlapping splits.
    rng = np.random.default_rng(5)
    R = rng.normal(0, 0.01, size=(240, 64))
    assert 0.35 < mt.pbo_cscv(R, n_blocks=16) < 0.65


def test_pbo_low_when_one_config_dominates_every_block():
    rng = np.random.default_rng(6)
    R = rng.normal(0, 0.01, size=(240, 32))
    R[:, 0] += 0.004  # dominant in every block
    assert mt.pbo_cscv(R, n_blocks=8) < 0.2


def test_summarise_is_reproducible():
    wealth = np.exp(np.cumsum(np.full(200, 0.0002)))
    eq = equity_from_wealth(wealth)

    class C:
        class project:
            seed = 42

        class metrics:
            trading_days_per_year = 250

            class bootstrap:
                n_bootstrap = 200
                block_length = None

        class acceptance:
            bootstrap_ci_level = 0.90

    a = mt.summarise(eq, None, C)
    b = mt.summarise(eq, None, C)
    assert pd.Series(a).fillna(-999.0).equals(pd.Series(b).fillna(-999.0))
    assert a["terminal_gold_wealth"] > 1.0
    assert a["max_rel_drawdown"] == pytest.approx(0.0, abs=1e-12)


def test_newey_west_tstat_flags_a_real_mean():
    rng = np.random.default_rng(9)
    x = rng.normal(0.002, 0.01, 300)
    assert mt.newey_west_tstat(x, lag=5) > 2.0
    y = rng.normal(0.0, 0.01, 300)
    assert abs(mt.newey_west_tstat(y, lag=5)) < 2.0
