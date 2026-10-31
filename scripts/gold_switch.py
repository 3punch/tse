"""Can a conviction-gated equity sleeve beat holding gold?

The research's standing conclusion is "nothing beat gold". But the comparison was
always stock-strategy vs gold-buy-and-hold, as if you had to choose one. We can
hold gold and switch a *part* of the book into equities when the model is
confident. That is a different question, and it is the one worth asking.

Rule (pre-registered before running):
    base      100% gold
    sleeve    30% into the Top-1 ranked name when its probability >= GATE
    hold      3 sessions (matches the model's label horizon)
    cost      1.25% round trip (frozen_rule main case), charged on traded weight
    marks     everything measured in GOLD units, so gold is exactly 1.0

Why the gate grid is only four values: the exploratory pass already showed the
edge rising with conviction across 0.0-0.7, and a fine grid above 0.7 would be
threshold-fishing. Four pre-declared values, all reported, no cherry-picking.

    python scripts/gold_switch.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
COST_RT = 0.0125
SLEEVE = 0.30
HOLD = 3
GATES = [0.70, 0.75, 0.80, 0.85]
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
                             values="proba", aggfunc="last")
             .reindex(close.index))

    gold = (pd.read_csv(ROOT / "data/raw/gold_daily.csv", parse_dates=["date"])
            .set_index("date")["gold_irr"].sort_index())
    gold = gold.reindex(close.index).ffill()
    return close, proba, gold


def simulate(close, proba, gold, gate: float) -> pd.DataFrame:
    """Daily wealth in gold units. Gold alone is a flat 1.0 by construction."""
    rank = proba.rank(axis=1, pct=True)
    dates = close.index
    wealth, rows = 1.0, []
    pos, held = None, 0

    for i in range(len(dates) - 1):
        d, nd = dates[i], dates[i + 1]
        r_gold = gold.iloc[i + 1] / gold.iloc[i] - 1

        # mark the current holding over one session, in gold units
        if pos is not None:
            px0 = close.at[d, pos] if pos in close.columns else np.nan
            px1 = close.at[nd, pos] if pos in close.columns else np.nan
            # A missing mark means the name did not trade. Treat it as flat
            # rather than letting one NaN poison the whole wealth path — the
            # first run of this script printed nan% for every gate because of it.
            r_stock = (px1 / px0 - 1) if (np.isfinite(px0) and np.isfinite(px1)
                                          and px0 > 0) else 0.0
            if not np.isfinite(r_gold):
                r_gold = 0.0
            wealth *= (1 + SLEEVE * ((1 + r_stock) / (1 + r_gold) - 1))
            held += 1
            if held >= HOLD:
                wealth *= (1 - COST_RT * SLEEVE)     # exit cost on the sleeve
                pos, held = None, 0
        else:
            wealth *= 1.0                            # 100% gold
            row = proba.loc[d].dropna() if d in proba.index else pd.Series(dtype=float)
            if len(row):
                cand = row.idxmax()
                rk = rank.at[d, cand] if cand in rank.columns else np.nan
                if row.max() >= gate and np.isfinite(rk) and rk >= 0.95:
                    pos, held = cand, 0
                    wealth *= (1 - COST_RT * SLEEVE)  # entry cost on the sleeve
        rows.append({"date": d, "wealth": wealth, "in_market": pos is not None})
    return pd.DataFrame(rows).set_index("date")


def stats(eq: pd.Series) -> dict:
    r = eq.pct_change().dropna()
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    vol = r.std() * np.sqrt(TRADING_DAYS)
    return {
        "vs_gold": eq.iloc[-1] - 1.0,
        "cagr_vs_gold": eq.iloc[-1] ** (1 / yrs) - 1,
        "sharpe": (r.mean() * TRADING_DAYS) / vol if vol > 0 else np.nan,
        "maxdd": (eq / eq.cummax() - 1).min(),
        "yrs": yrs,
    }


def main() -> None:
    close, proba, gold = load()
    print("wealth measured in GOLD units — holding gold alone is exactly 1.000\n")
    print(f"{'gate':>6s}{'trades':>8s}{'vsGold':>10s}{'CAGR/G':>9s}"
          f"{'Sharpe':>8s}{'maxDD':>9s}   | holdout 2025+")
    for g in GATES:
        sim = simulate(close, proba, gold, g)
        s = stats(sim["wealth"])
        trades = int((sim["in_market"] & ~sim["in_market"].shift(1).fillna(False)).sum())
        ho = sim[sim.index >= HOLDOUT]
        hs = stats(ho["wealth"] / ho["wealth"].iloc[0])
        print(f"{g:>6.2f}{trades:>8d}{s['vs_gold']:>9.1%}{s['cagr_vs_gold']:>9.2%}"
              f"{s['sharpe']:>8.2f}{s['maxdd']:>9.1%}   | {hs['vs_gold']:>+7.1%} "
              f"({hs['sharpe']:+.2f})")

    print("\nreference: gold CAGR_abs over the window was +104.8% (from gold_overlay.py)")
    print("a positive vsGold with maxDD near 0 would be the interesting case.")
    print("vsGold of a few percent over 4.4 years is indistinguishable from zero.")


if __name__ == "__main__":
    main()
