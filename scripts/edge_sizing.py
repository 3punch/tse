"""Edge-proportional sizing: hold several names, weight by predicted net edge.

The earlier gold_switch.py took ONE name at a time with a fixed 30% sleeve. That
wastes information: on any given day there are often several high-conviction
names, and the model says some are much better than others. The user's point was
exactly this — we choose the size, so size should follow the edge, and the cost
should be subtracted from the predicted edge before deciding.

Rule (pre-registered before running):
  candidates  proba >= GATE and cross-sectional rank >= 0.95
  expected    e_i = calibrated mean excess over gold for that proba bucket,
              fitted ONLY on the in-sample period (before HOLDOUT)
  net edge    n_i = e_i - COST_RT          (the cost is taken off the forecast)
  weight      w_i = clip(n_i / K, 0, W_MAX); total sleeve capped at SLEEVE_MAX
  hold        H sessions, then re-mark and rebalance
  cost        COST_RT charged on the traded weight at each rebalance
  marks       everything in GOLD units, so holding gold alone is exactly 1.0

Two disciplines that make this honest:
  * the proba -> excess calibration is fitted on 2021-2024 only and applied
    unchanged to 2025+; fitting it on all data would leak the holdout into the
    sizing rule
  * H is fixed at 5, because the horizon scan showed the edge peaks at 5-10
    sessions (+2.68%) and decays to zero by 30. Longer is not better here.

    python scripts/edge_sizing.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
COST_RT = 0.0125
HOLD = 5
GATES = [0.70, 0.75, 0.80]
W_MAX = 0.15          # no single name above 15%
SLEEVE_MAX = 0.60     # total equity sleeve cap
K = 0.04              # a 4% net edge fills one name to W_MAX
HOLDOUT = pd.Timestamp("2025-01-01")
TRADING_DAYS = 240


def load():
    p = pd.read_parquet(ROOT / "data/processed/panel_v2.parquet",
                        columns=["session_date", "symbol", "close"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    close = p.pivot(index="session_date", columns="symbol", values="close").sort_index()
    oos = pd.read_parquet(ROOT / "data/processed/oos_proba_h3.parquet")
    oos["session_date"] = pd.to_datetime(oos["session_date"])
    proba = (oos.pivot_table(index="session_date", columns="symbol",
                             values="proba", aggfunc="last").reindex(close.index))
    gold = (pd.read_csv(ROOT / "data/raw/gold_daily.csv", parse_dates=["date"])
            .set_index("date")["gold_irr"].sort_index()).reindex(close.index).ffill()
    return close, proba, gold


def excess_matrix(close, gold, h: int) -> pd.DataFrame:
    rs = close.shift(-h) / close - 1
    rg = gold.shift(-h) / gold - 1
    return (1 + rs).div(1 + rg, axis=0) - 1


def calibrate(proba, rel, mask: pd.Series) -> tuple[list[float], list[float]]:
    """Map probability -> expected excess, using in-sample rows only."""
    rank = proba.rank(axis=1, pct=True)
    sel = (rank >= 0.95) & mask.values[:, None]
    pairs = sel.stack().reset_index()
    pairs.columns = ["session_date", "symbol", "on"]
    pairs = pairs[pairs["on"]].drop(columns="on")
    pairs["proba"] = [proba.at[a, b] for a, b in zip(pairs.session_date, pairs.symbol)]
    pairs["excess"] = [rel.at[a, b] if b in rel.columns else np.nan
                       for a, b in zip(pairs.session_date, pairs.symbol)]
    pairs = pairs.dropna(subset=["excess"])
    edges = np.arange(0.0, 1.01, 0.05)
    pairs["b"] = pd.cut(pairs["proba"], edges)
    means = pairs.groupby("b", observed=True)["excess"].mean()
    centres = [float(i.mid) for i in means.index]
    return centres, [float(v) for v in means.values]


def lookup(x: float, centres: list[float], values: list[float]) -> float:
    if not centres:
        return 0.0
    i = int(np.argmin([abs(c - x) for c in centres]))
    v = values[i]
    return v if np.isfinite(v) else 0.0


def simulate(close, proba, gold, gate: float, centres, values, start=None) -> pd.Series:
    rank = proba.rank(axis=1, pct=True)
    dates = close.index
    wealth, curve = 1.0, []
    weights: dict[str, float] = {}
    held = 0

    for i in range(len(dates) - 1):
        d, nd = dates[i], dates[i + 1]
        if start is not None and d < start:
            curve.append((d, np.nan))
            continue

        r_gold = gold.iloc[i + 1] / gold.iloc[i] - 1
        if not np.isfinite(r_gold):
            r_gold = 0.0

        # mark existing sleeve
        for sym, w in weights.items():
            px0 = close.at[d, sym] if sym in close.columns else np.nan
            px1 = close.at[nd, sym] if sym in close.columns else np.nan
            r = (px1 / px0 - 1) if (np.isfinite(px0) and np.isfinite(px1) and px0 > 0) else 0.0
            wealth *= (1 + w * ((1 + r) / (1 + r_gold) - 1))

        held += 1
        if held >= HOLD:
            # rebalance: pay cost on the weight actually traded
            row = proba.loc[d].dropna()
            new: dict[str, float] = {}
            if len(row):
                for sym, pv in row.items():
                    if pv >= gate and np.isfinite(rank.at[d, sym]) and rank.at[d, sym] >= 0.95:
                        e = lookup(float(pv), centres, values)
                        n = e - COST_RT
                        if n > 0:
                            new[sym] = min(W_MAX, n / K)
            tot = sum(new.values())
            if tot > SLEEVE_MAX:
                new = {k: v * SLEEVE_MAX / tot for k, v in new.items()}
            turnover = sum(abs(new.get(s, 0) - weights.get(s, 0))
                           for s in set(new) | set(weights))
            wealth *= (1 - COST_RT * min(turnover, 2 * SLEEVE_MAX))
            weights, held = new, 0

        curve.append((d, wealth))

    s = pd.Series(dict(curve)).dropna()
    return s / s.iloc[0]


def stats(eq: pd.Series) -> dict:
    r = eq.pct_change().dropna()
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    vol = r.std() * np.sqrt(TRADING_DAYS)
    return {"vs_gold": eq.iloc[-1] - 1, "cagr": eq.iloc[-1] ** (1 / yrs) - 1,
            "sharpe": (r.mean() * TRADING_DAYS) / vol if vol > 0 else np.nan,
            "maxdd": (eq / eq.cummax() - 1).min(), "yrs": yrs}


def main() -> None:
    close, proba, gold = load()
    rel = excess_matrix(close, gold, HOLD)
    insample = close.index < HOLDOUT
    centres, values = calibrate(proba, rel, pd.Series(insample, index=close.index))

    print(f"calibration fitted on in-sample only ({insample.sum()} sessions, "
          f"holdout {len(close) - insample.sum()}):")
    for c, v in zip(centres, values):
        if c >= 0.6:
            print(f"   proba~{c:.2f} -> expected excess {v * 100:+.2f}%")

    print(f"\nhold {HOLD} sessions · cost {COST_RT:.2%} per round trip · "
          f"marks in GOLD units (gold alone = 1.000)")
    print(f"\n{'gate':>6s}{'vsGold':>10s}{'CAGR/G':>9s}{'Sharpe':>8s}{'maxDD':>9s}"
          f"   | holdout 2025+")
    for g in GATES:
        eq = simulate(close, proba, gold, g, centres, values)
        s = stats(eq)
        ho = eq[eq.index >= HOLDOUT]
        hs = stats(ho / ho.iloc[0]) if len(ho) > 10 else {"vs_gold": np.nan, "sharpe": np.nan}
        print(f"{g:>6.2f}{s['vs_gold']:>9.1%}{s['cagr']:>9.2%}{s['sharpe']:>8.2f}"
              f"{s['maxdd']:>9.1%}   | {hs['vs_gold']:>+7.1%} ({hs['sharpe']:+.2f})")

    print("\nif vsGold is positive AND maxDD stays small, sizing is doing real work.")
    print("if vsGold is negative, the per-trade edge was not enough to pay turnover.")


if __name__ == "__main__":
    main()
