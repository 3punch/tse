"""Rigorous correlation test for news sentiment and news volume, 6 months.

The one-month test had a fatal weakness: 23 daily observations cannot separate a
real effect from noise, and the message-level t-stat of 4.63 was fiction because
1,045 messages sat on only 23 forward returns.

This version fixes both:

1. **Newey-West (HAC) standard errors.** Daily forward returns overlap: a 3-day
   forward window uses each day three times. OLS with plain standard errors
   understates the variance. HAC with lag = horizon - 1 is the standard remedy,
   and it is why a raw t of 2.0 can collapse to 1.0.

2. **Volume as an explicit competitor.** The one-month run showed the LLM score
   correlates -0.56 with news count, and that count alone predicts returns
   (quiet days +1.97% vs loud +0.16%). So every regression here reports the
   sentiment coefficient WITH volume in the model. If sentiment only works
   alone, it was volume all along.

    python scripts/tg_corr_6m.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "reports" / "tg_sentiment_month.parquet"


def ew_returns() -> pd.Series:
    p = pd.read_parquet(ROOT / "data/processed/panel_v2.parquet",
                        columns=["session_date", "symbol", "close"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    wide = p.pivot(index="session_date", columns="symbol", values="close").sort_index()
    return wide.pct_change().mean(axis=1).dropna()


def build() -> pd.DataFrame:
    df = pd.read_parquet(LABELS)
    df["date"] = pd.to_datetime(df["date"])
    df["day"] = df["date"].dt.normalize()
    rel = df[df["relevant"]]

    d = pd.DataFrame({
        "llm": rel.groupby("day")["score"].mean(),
        "net": rel.groupby("day").apply(
            lambda g: ((g.direction == "positive").sum()
                       - (g.direction == "negative").sum()) / max(len(g), 1),
            include_groups=False),
        "nrel": rel.groupby("day").size(),
        "nall": df.groupby("day").size(),
        "old_sent": df.groupby("day")["old_sent"].mean(),
        "old_impact": df.groupby("day")["old_impact"].mean(),
    }).sort_index()

    r = ew_returns()
    for h in (1, 3, 5):
        d[f"fwd{h}"] = (1 + r).rolling(h).apply(np.prod, raw=True).shift(-h).reindex(d.index) - 1
    d = d.dropna(subset=["fwd1"])
    # Volume and sentiment are on very different scales; standardise for the
    # regressions so coefficients are comparable.
    for c in ("llm", "net", "nrel", "old_sent", "old_impact"):
        d[f"z_{c}"] = (d[c] - d[c].mean()) / d[c].std(ddof=0)
    return d


def hac(d: pd.DataFrame, y: str, xs: list[str], lag: int) -> None:
    """OLS with Newey-West errors. Prints coefficient, HAC t, and R^2."""
    X = sm.add_constant(d[xs])
    fit = sm.OLS(d[y], X).fit(cov_type="HAC", cov_kwds={"maxlags": max(lag, 1)})
    parts = []
    for x in xs:
        parts.append(f"{x}={fit.params[x]:+.4f} (t={fit.tvalues[x]:+.2f})")
    print(f"    {' + '.join(xs):46s} {'  '.join(parts)}  R2={fit.rsquared:.3f}")


def main() -> None:
    d = build()
    print(f"trading days: {len(d)}   ({d.index.min().date()} -> {d.index.max().date()})")
    print(f"messages/day: median {d['nall'].median():.0f} all, {d['nrel'].median():.0f} relevant")
    print()

    print("correlation with forward EW return (Pearson / Spearman):")
    print(f"  {'signal':12s}{'fwd1':>16s}{'fwd3':>16s}{'fwd5':>16s}")
    for c in ("llm", "net", "nrel", "old_sent", "old_impact"):
        cells = []
        for h in (1, 3, 5):
            col = f"fwd{h}"
            pe = d[c].corr(d[col])
            sp = d[c].corr(d[col], method="spearman")
            cells.append(f"{pe:+.2f}/{sp:+.2f}")
        print(f"  {c:12s}" + "".join(f"{x:>16s}" for x in cells))

    for h in (1, 3, 5):
        lag = max(h - 1, 1)
        print(f"\nfwd{h} — OLS with Newey-West (maxlags={lag}):")
        y = f"fwd{h}"
        hac(d, y, ["z_llm"], lag)
        hac(d, y, ["z_nrel"], lag)
        hac(d, y, ["z_llm", "z_nrel"], lag)
        hac(d, y, ["z_old_impact", "z_nrel"], lag)

    print("\nvolume terciles (does quiet news precede strength?):")
    d["tercile"] = pd.qcut(d["nrel"], 3, labels=["quiet", "normal", "loud"])
    print(d.groupby("tercile", observed=True)["fwd1"]
          .agg(["mean", "count", "std"]).to_string())
    t = d.groupby("tercile", observed=True)["fwd1"]
    print(f"\n  quiet - loud = {t.mean()['quiet'] - t.mean()['loud']:+.4%} per day")


if __name__ == "__main__":
    main()
