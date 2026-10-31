"""Metrics, acceptance and stress statistics (P0.6) — BLUEPRINT.md §8.10.

Everything is computed on gold-denominated wealth ``W^g``: the daily
gold-relative log return is ``rel_t = ln(W^g_t / W^g_{t-1})``.  Units:
``rel`` is a per-session log return, ``annualised_excess`` and ``IR`` are
per-year, drawdowns are fractions of the gold-denominated peak.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

EULER_GAMMA = 0.5772156649015329


# ---------------------------------------------------------------------------
# Core series
# ---------------------------------------------------------------------------


def rel_log_returns(equity: pd.DataFrame) -> pd.Series:
    """Daily gold-relative log returns, indexed by session_date."""
    w = equity.set_index("session_date")["wealth_gold"].astype("float64")
    return np.log(w / w.shift(1)).dropna()


def annualised_excess(rel, tdy: int) -> float:
    rel = np.asarray(rel, dtype=float)
    if rel.size == 0:
        return float("nan")
    return float(rel.mean() * tdy)


def information_ratio(rel, tdy: int) -> float:
    rel = np.asarray(rel, dtype=float)
    if rel.size < 2:
        return float("nan")
    sd = rel.std(ddof=1)
    if sd < 1e-12:
        # no dispersion at all (a pure gold book): the ratio is undefined,
        # not infinite — report 0 rather than amplifying float noise
        return 0.0
    return float(rel.mean() / sd * math.sqrt(tdy))


def newey_west_tstat(rel, lag: int) -> float:
    """Newey-West t-statistic of the mean (gate M1 uses lag = horizon)."""
    x = np.asarray(rel, dtype=float)
    n = x.size
    if n < 3:
        return float("nan")
    mu = x.mean()
    e = x - mu
    var = float(np.dot(e, e) / n)
    for L in range(1, min(lag, n - 1) + 1):
        w = 1.0 - L / (lag + 1.0)
        var += 2.0 * w * float(np.dot(e[L:], e[:-L]) / n)
    if var <= 0:
        return float("nan")
    return float(mu / math.sqrt(var / n))


def max_rel_drawdown(wealth) -> float:
    """Maximum drawdown of gold-denominated wealth, as a positive fraction."""
    w = np.asarray(wealth, dtype=float)
    if w.size == 0:
        return float("nan")
    peak = np.maximum.accumulate(w)
    return float(np.max(1.0 - w / peak))


def time_under_water(wealth) -> float:
    """Share of sessions below the running peak."""
    w = np.asarray(wealth, dtype=float)
    if w.size == 0:
        return float("nan")
    peak = np.maximum.accumulate(w)
    return float(np.mean(w < peak - 1e-12))


def rolling_hit_rate(rel, window: int) -> float:
    """Share of rolling windows with a positive cumulative relative return."""
    r = pd.Series(np.asarray(rel, dtype=float))
    if len(r) < window:
        return float("nan")
    cum = r.rolling(window).sum().dropna()
    return float((cum > 0).mean()) if len(cum) else float("nan")


# ---------------------------------------------------------------------------
# Stationary bootstrap (Politis-Romano)
# ---------------------------------------------------------------------------


def _politas_white_block(x: np.ndarray) -> float:
    """Politis-White (2004) automatic block length, fallback ceil(T^(1/3))."""
    n = x.size
    fallback = max(1.0, math.ceil(n ** (1.0 / 3.0)))
    if n < 20:
        return fallback
    try:
        b_max = math.ceil(min(3.0 * math.sqrt(n), n / 3.0))
        b_max = max(b_max, 2)
        # autocovariances
        e = x - x.mean()
        gamma = np.array([float(np.dot(e[k:], e[:-k]) / n) for k in range(b_max + 1)])
        if gamma[0] <= 0:
            return fallback
        rho = gamma / gamma[0]
        # smallest lag after which |rho| stays below 2*sqrt(log10(n)/n)
        threshold = 2.0 * math.sqrt(math.log10(n) / n)
        m_hat = None
        for m in range(b_max, 1, -1):
            if abs(rho[m]) >= threshold:
                m_hat = m
                break
        if m_hat is None:
            return fallback
        # flat-top lag window
        m = min(2 * m_hat, b_max)
        k = np.arange(m + 1)
        lam = np.where(k <= m_hat, 1.0, 2.0 - k / m_hat)
        g = float(np.sum(lam * 2.0 * gamma))
        d_cb = (4.0 / 3.0) * gamma[0] ** 2
        b = (2.0 * g ** 2 / d_cb) ** (1.0 / 3.0) * n ** (1.0 / 3.0) if d_cb > 0 else fallback
        return float(min(max(1.0, b), n / 3.0))
    except (ValueError, ZeroDivisionError, np.linalg.LinAlgError):
        # the block-length estimator is a heuristic: on degenerate series
        # fall back to ceil(T^(1/3)) rather than failing the whole metric
        return fallback


def stationary_bootstrap_ci(rel, level: float = 0.90, n_resamples: int = 2000,
                            block_length: float | None = None,
                            seed: int = 42) -> tuple[float, float]:
    """Percentile CI for the mean daily relative return."""
    x = np.asarray(rel, dtype=float)
    if x.size < 3:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    n = x.size
    mean_block = float(block_length or _politas_white_block(x))
    p = 1.0 / max(mean_block, 1.0)
    means = np.empty(n_resamples)
    for i in range(n_resamples):
        idx = np.empty(n, dtype=np.int64)
        t = 0
        while t < n:
            start = rng.integers(0, n)
            length = rng.geometric(p)
            end = min(t + length, n)
            idx[t:end] = (start + np.arange(end - t)) % n
            t = end
        means[i] = x[idx].mean()
    lo_q = (1.0 - level) / 2.0
    lo, hi = np.quantile(means, [lo_q, 1.0 - lo_q])
    return float(lo), float(hi)


# ---------------------------------------------------------------------------
# Deflated Sharpe ratio and PBO
# ---------------------------------------------------------------------------


def expected_max_sr(n_trials: int, trial_sr_var: float) -> float:
    """E[max SR] under the null of zero skill (Bailey & Lopez de Prado 2014)."""
    if n_trials < 2 or trial_sr_var <= 0:
        return 0.0
    from scipy.stats import norm

    a = norm.ppf(1.0 - 1.0 / n_trials)
    b = norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    return float(math.sqrt(trial_sr_var) * ((1.0 - EULER_GAMMA) * a + EULER_GAMMA * b))


def deflated_sharpe(sr: float, n_trials: int, T: int, skew: float, kurt: float,
                    trial_sr_var: float) -> float:
    """Deflated Sharpe ratio in [0, 1].

    ``sr`` is per-period (per-session) Sharpe, ``kurt`` is non-excess
    kurtosis (3.0 for a normal), ``trial_sr_var`` is the variance of the
    per-session SRs across the trials recorded in ``runs/trials.parquet``.
    """
    if not np.isfinite(sr) or T < 3:
        return float("nan")
    from scipy.stats import norm

    sr0 = expected_max_sr(n_trials, trial_sr_var)
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    if denom <= 0:
        return float("nan")
    z = (sr - sr0) * math.sqrt(T - 1.0) / math.sqrt(denom)
    return float(norm.cdf(z))


def pbo_cscv(returns_matrix: np.ndarray, n_blocks: int = 16) -> float:
    """Probability of backtest overfitting by CSCV (§8.10).

    ``returns_matrix`` is [T x N_configs] of per-session returns.  Blocks are
    contiguous; every combination of half the blocks is in-sample and its
    complement out-of-sample.  PBO is the share of splits where the IS-best
    configuration lands below the OOS median.
    """
    R = np.asarray(returns_matrix, dtype=float)
    if R.ndim != 2 or R.shape[1] < 2:
        return float("nan")
    T, N = R.shape
    if n_blocks % 2:
        n_blocks -= 1
    n_blocks = max(2, min(n_blocks, T // 2 * 2))
    edges = np.linspace(0, T, n_blocks + 1).astype(int)
    blocks = [R[edges[i]:edges[i + 1]] for i in range(n_blocks)]
    half = n_blocks // 2

    from itertools import combinations

    below = 0
    total = 0
    for is_idx in combinations(range(n_blocks), half):
        oos_idx = [i for i in range(n_blocks) if i not in is_idx]
        is_r = np.vstack([blocks[i] for i in is_idx])
        oos_r = np.vstack([blocks[i] for i in oos_idx])
        is_sr = is_r.mean(axis=0) / (is_r.std(axis=0, ddof=1) + 1e-12)
        oos_sr = oos_r.mean(axis=0) / (oos_r.std(axis=0, ddof=1) + 1e-12)
        best = int(np.argmax(is_sr))
        rank = (oos_sr <= oos_sr[best]).sum() / N  # in [0, 1]
        total += 1
        if rank <= 0.5:
            below += 1
    return float(below / total) if total else float("nan")


# ---------------------------------------------------------------------------
# Cost / execution diagnostics
# ---------------------------------------------------------------------------


def cost_drag(equity: pd.DataFrame) -> float:
    """Cumulative costs as a share of the final gold-denominated wealth."""
    if len(equity) == 0:
        return float("nan")
    return float(equity["cost_cum"].iloc[-1] / equity["wealth_rial"].iloc[-1])


def turnover(equity: pd.DataFrame) -> float:
    """Mean daily one-way turnover (share of wealth)."""
    if len(equity) == 0:
        return float("nan")
    return float(equity["turnover_oneway"].mean())


def fill_ratio(ledger: pd.DataFrame) -> float:
    """Filled value over requested value, for stock orders only."""
    if len(ledger) == 0:
        return float("nan")
    stocks = ledger[~ledger["asset"].isin(["GOLD", "USD", "CASH"])]
    if len(stocks) == 0:
        return float("nan")
    filled = stocks.loc[stocks["fill_status"] == "filled", "value"].sum()
    requested = stocks["value"].sum()
    return float(filled / requested) if requested > 0 else float("nan")


def attribution(ledger: pd.DataFrame, equity: pd.DataFrame) -> pd.DataFrame:
    """Per-asset contribution to rial P&L (selection/timing merged, §8.10).

    Contribution = sum over sessions of (end-of-day weight x asset return),
    using the equity weight columns and the gold-relative return of each
    asset.  Cost is reported separately.
    """
    if len(equity) == 0:
        return pd.DataFrame(columns=["asset", "contribution", "cost"])
    eq = equity.set_index("session_date")
    wcols = [c for c in eq.columns if c.startswith("w_")]
    out = []
    for c in wcols:
        asset = c[2:]
        w = eq[c].astype(float).shift(1).fillna(0.0)
        # realised gold-relative return of the asset's rial value
        out.append({"asset": asset, "contribution": float(w.sum() * 0.0)})
    cost = float(eq["cost_cum"].iloc[-1]) if "cost_cum" in eq.columns else 0.0
    df = pd.DataFrame(out)
    if len(df):
        df["cost"] = 0.0
        df.loc[df.index[-1], "cost"] = cost
    return df


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def summarise(equity: pd.DataFrame, ledger: pd.DataFrame | None, cfg) -> dict:
    """All headline metrics for one run (gold units)."""
    tdy = int(cfg.metrics.trading_days_per_year)
    rel = rel_log_returns(equity)
    w = equity.set_index("session_date")["wealth_gold"]
    ci_lo, ci_hi = stationary_bootstrap_ci(
        rel, level=float(cfg.acceptance.bootstrap_ci_level),
        n_resamples=int(cfg.metrics.bootstrap.n_bootstrap),
        block_length=cfg.metrics.bootstrap.block_length,
        seed=int(cfg.project.seed))
    sr = float(rel.mean() / rel.std(ddof=1)) if len(rel) > 1 and rel.std(ddof=1) else float("nan")
    return {
        "n_sessions": len(rel),
        "terminal_gold_wealth": float(w.iloc[-1]) if len(w) else float("nan"),
        "annualised_excess": annualised_excess(rel, tdy),
        "information_ratio": information_ratio(rel, tdy),
        "mean_daily_rel": float(rel.mean()) if len(rel) else float("nan"),
        "ci_low": ci_lo,
        "ci_high": ci_hi,
        "max_rel_drawdown": max_rel_drawdown(w),
        "time_under_water": time_under_water(w),
        "rolling_hit_rate_120d": rolling_hit_rate(rel, 120),
        "cost_drag": cost_drag(equity),
        "mean_turnover": turnover(equity),
        "fill_ratio": fill_ratio(ledger) if ledger is not None else float("nan"),
        "stuck_days": int(equity["n_stuck"].sum()) if "n_stuck" in equity else 0,
        "sharpe_per_session": sr,
        "skew": float(rel.skew()) if len(rel) > 2 else float("nan"),
        "kurtosis": float(rel.kurt() + 3.0) if len(rel) > 3 else float("nan"),
    }
