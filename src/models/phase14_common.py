"""phase14_common.py — shared walk-forward + friction + metrics core.

All Phase-14 tracks import from here. Rules enforced centrally:
trailing windows only, per-leg fees, turnover accounting,
benchmark comparison, JSON/CSV reproducibility.
"""
from __future__ import annotations
from pathlib import Path
import json
import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
P14 = REPO_ROOT / ".cache" / "phase14"
P14.mkdir(parents=True, exist_ok=True)

FEES = {"TSE": 0.006, "GOLD": 0.00075, "USD": 0.002, "CRYPTO": 0.0005,
        "CASH": 0.0}
SLIP = {"TSE": 0.002, "GOLD": 0.0005, "USD": 0.001, "CRYPTO": 0.0002,
        "CASH": 0.0}

YEARS = [2022, 2023, 2024, 2025]


def load_tse() -> pd.DataFrame:
    d = pd.read_parquet(REPO_ROOT / ".cache/phase8/dataset_1d.parquet")
    d["DateTime"] = pd.to_datetime(d["DateTime"])
    return d.sort_values(["Symbol", "DateTime"]).reset_index(drop=True)


def tse_panels(d: pd.DataFrame):
    px = d.pivot(index="DateTime", columns="Symbol", values="Close").sort_index()
    px = px.ffill(limit=5)
    ret = px.pct_change()
    vol = d.pivot(index="DateTime", columns="Symbol", values="Volume").sort_index()
    return px, ret, vol


def perf_stats(eq: pd.Series) -> dict:
    r = eq.pct_change().dropna()
    n = len(eq)
    yrs = max(n / 252.0, 1e-9)
    cum = float(eq.iloc[-1] / eq.iloc[0] - 1) * 100
    ann = (float(eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100
    dd = float(((eq.cummax() - eq) / eq.cummax()).max()) * 100
    sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(252)) if len(r) > 5 else 0.0
    dn = r[r < 0].std()
    so = float(r.mean() / (dn + 1e-12) * np.sqrt(252)) if len(r) > 5 else 0.0
    win = float((r > 0).mean() * 100)
    return {"cum_pct": round(cum, 2), "ann_pct": round(ann, 2),
            "maxdd_pct": round(dd, 2), "sharpe": round(sh, 3),
            "sortino": round(so, 3), "win_rate_pct": round(win, 1)}


def turnover_cost(turnover: float, leg: str = "TSE") -> float:
    return turnover * (FEES[leg] + SLIP[leg])


def rank_ic(pred: pd.DataFrame, fwd: pd.DataFrame) -> dict:
    """Spearman rank IC per date, causal (pred at t vs fwd ret t->t+h)."""
    ics = []
    for dt in pred.index.intersection(fwd.index):
        a, b = pred.loc[dt].rank(), fwd.loc[dt].rank()
        m = a.notna() & b.notna()
        if m.sum() >= 5:
            ics.append(float(a[m].corr(b[m], method="spearman")))
    s = pd.Series(ics)
    return {"mean_ic": round(float(s.mean()), 4) if len(s) else 0.0,
            "ir": round(float(s.mean() / (s.std() + 1e-12)), 3) if len(s) else 0.0,
            "hit": round(float((s > 0).mean() * 100), 1) if len(s) else 0.0,
            "n": int(len(s))}


def topk_backtest(scores: pd.DataFrame, fwd_ret: pd.DataFrame, k: int = 4,
                  hold: int = 5, leg: str = "TSE", short: bool = False,
                  start_year: int = 2022) -> tuple[pd.Series, dict]:
    """ causal top-k rotation: at each date pick top-k scores, hold `hold`
    sessions equal-weight; costs on each rebalance. Returns (equity, info)."""
    dates = scores.index[scores.index.year >= start_year]
    eq, turn, n_tr = [1.0], 0.0, 0
    w_prev = pd.Series(0.0, index=scores.columns)
    eq_idx = [dates[0]]
    for i in range(0, len(dates) - hold, hold):
        d0 = dates[i]
        top = scores.loc[d0].nlargest(k).index
        w = pd.Series(0.0, index=scores.columns)
        w[top] = (1.0 / k) * (-1.0 if short else 1.0)
        t = float((w - w_prev).abs().sum())
        turn += t
        cost = turnover_cost(t, leg)
        seg = fwd_ret.loc[d0:].iloc[1:hold + 1]
        if len(seg) == 0:
            break
        gr = float((seg * w).sum(axis=1).mean()) if not short else \
            float((seg * w).sum(axis=1).mean())
        for dt, row in seg.iterrows():
            eq.append(eq[-1] * (1 + float((row * w).sum()) - cost / max(len(seg), 1)))
            eq_idx.append(dt)
        w_prev = w
        n_tr += 1
    e = pd.Series(eq, index=pd.DatetimeIndex(eq_idx))
    e = e[~e.index.duplicated(keep="first")].sort_index()
    fees = turnover_cost(turn, leg)
    info = {"turnover": round(turn, 1), "fees": round(fees, 3),
            "rebalances": n_tr}
    return e, info
