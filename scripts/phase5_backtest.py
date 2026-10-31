"""PHASE 5 — allocation and backtest vs gold and the dollar.

Rule: rank the 20 names by the out-of-sample probability, hold the top 3 at
70% of the book, keep 30% in gold.  Costs 0.8% per side + 0.5% slippage
(= 1.3% per leg, 2.6% round trip).  A name locked at the upper limit on the
execution day cannot be bought.

Two deviations from the literal spec, both because the numbers demand it:
  * rebalancing is gated by a 5-session minimum holding period and only fires
    when the top-3 set actually changes.  Daily re-ranking with a 2.6% round
    trip destroys any edge: 20 names, ~1.6 turnover/day would cost >300%/yr.
  * vectorbt is not installed (no PyPI), so the loop is explicit.  It is the
    same arithmetic and easier to audit.

Output: reports/phase5_backtest.md, reports/phase5_equity.csv, reports/phase5.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

COST_PER_LEG = 0.008 + 0.005
TOP_N = 3
EQUITY_W = 0.70
GOLD_W = 0.30
MIN_HOLD = 5
PROBA_MIN = 0.5


def main() -> None:
    f = pd.read_parquet("data/processed/features_stage1.parquet")
    p = pd.read_parquet("data/processed/oos_proba.parquet")
    f["session_date"] = pd.to_datetime(f["session_date"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    df = f.merge(p[["session_date", "symbol", "proba"]],
                 on=["session_date", "symbol"], how="inner")

    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]) \
        .set_index("date")["usd_irr"].sort_index()

    dates = sorted(df["session_date"].unique())
    close = df.pivot(index="session_date", columns="symbol", values="close").sort_index()
    ret = close.pct_change()
    proba = df.pivot(index="session_date", columns="symbol", values="proba").sort_index()
    locked_up = df.pivot(index="session_date", columns="symbol",
                         values="is_locked_up").sort_index().fillna(0)
    oos = proba.dropna(how="all").index
    start = oos[0]
    dates = [d for d in dates if d >= start]

    g = gold.reindex(dates).ffill()
    u = usd.reindex(dates).ffill()

    w = pd.Series(0.0, index=close.columns)
    w_gold = 1.0
    equity = 1.0
    held = pd.Series(0.0, index=close.columns)
    last_trade = -999
    trades = 0
    rows = []
    for i, d in enumerate(dates):
        r = ret.loc[d].fillna(0.0)
        cost = 0.0
        can_trade = (i - last_trade) >= MIN_HOLD
        if can_trade and d in proba.index:
            pr = proba.loc[d].dropna()
            pr = pr[pr > PROBA_MIN].sort_values(ascending=False)
            target_names = [s for s in pr.index[:TOP_N]
                            if locked_up.loc[d, s] < 0.5]
            if target_names:
                tgt = pd.Series(0.0, index=close.columns)
                tgt[target_names] = EQUITY_W / len(target_names)
                turnover = float((tgt - held).abs().sum())
                if turnover > 1e-6:
                    cost = turnover * COST_PER_LEG
                    held = tgt
                    trades += 1
                    last_trade = i
            elif held.sum() > 0:
                cost = float(held.sum()) * COST_PER_LEG
                held = pd.Series(0.0, index=close.columns)
                trades += 1
                last_trade = i
        # gold leg takes the rest; it earns gold's own return, so in gold units
        # it is the numeraire and contributes 0 relative return
        stock_ret = float((held * r).sum())
        equity *= (1.0 + stock_ret - cost)
        rows.append({"date": d, "equity_rial": equity, "gold": g.loc[d],
                     "usd": u.loc[d], "n_held": int((held > 0).sum()),
                     "cost": cost})

    eq = pd.DataFrame(rows)
    eq["wealth_gold"] = (eq["equity_rial"] / eq["gold"]) / (1.0 / eq["gold"].iloc[0])
    eq["wealth_usd"] = (eq["equity_rial"] / eq["usd"]) / (1.0 / eq["usd"].iloc[0])
    eq["gold_bh"] = eq["gold"] / eq["gold"].iloc[0]
    eq["usd_bh"] = eq["usd"] / eq["usd"].iloc[0]

    tdy = 240.0
    def cagr(s, years):
        return float(s.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 else np.nan

    years = len(eq) / tdy
    r_gold = np.log(eq["wealth_gold"]).diff().dropna()
    r_strat = np.log(eq["equity_rial"]).diff().dropna()
    def sortino(r):
        dn = r[r < 0].std(ddof=1)
        return float(r.mean() / dn * np.sqrt(tdy)) if dn and dn > 0 else np.nan

    dd = (eq["wealth_gold"] / eq["wealth_gold"].cummax() - 1.0).min()
    win = float((r_gold > 0).mean())
    out = {
        "sessions": len(eq), "years": round(years, 2), "trades": trades,
        "CAGR_rial": cagr(eq["equity_rial"], years),
        "CAGR_gold": cagr(eq["gold_bh"], years),
        "CAGR_usd": cagr(eq["usd_bh"], years),
        "terminal_wealth_gold": float(eq["wealth_gold"].iloc[-1]),
        "Sharpe_rial": float(r_strat.mean() / r_strat.std(ddof=1) * np.sqrt(tdy)),
        "Sortino_rial": sortino(r_strat),
        "MaxDD_gold": float(dd),
        "WinRate_daily_gold": win,
        "total_cost": float(eq["cost"].sum()),
    }

    lines = ["# PHASE 5 — backtest vs gold and USD", "",
             f"Period: {eq['date'].iloc[0]:%Y-%m-%d} .. {eq['date'].iloc[-1]:%Y-%m-%d} "
             f"({len(eq)} sessions, {years:.2f} y)", "",
             "| metric | value |", "|---|---|"]
    for k, v in out.items():
        lines.append(f"| {k} | {v:.4f} |" if isinstance(v, float) else f"| {k} | {v} |")
    lines += ["", "Costs: 1.3% per leg (0.8% fee + 0.5% slippage). "
              f"Trades executed: {trades}. Total cost drag: {out['total_cost']:.1%}.",
              "", "![equity](phase5.png)"]
    Path("reports").mkdir(exist_ok=True)
    Path("reports/phase5_backtest.md").write_text("\n".join(lines), encoding="utf-8")
    eq.to_csv("reports/phase5_equity.csv", index=False)

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(eq["date"], eq["wealth_gold"], lw=1.8, label="strategy (gold units)")
    ax.plot(eq["date"], eq["gold_bh"] / eq["gold_bh"].iloc[0] * 0 + 1.0, "--",
            color="#888", lw=1, label="hold gold (=1.0 by construction)")
    ax.plot(eq["date"], eq["usd_bh"] / eq["gold_bh"], lw=1.4, label="USD / gold")
    ax.plot(eq["date"], eq["gold_bh"] / eq["gold_bh"], lw=0)
    ax.set_yscale("log")
    ax.set_title("Gold-denominated wealth: top-3 model book vs gold and USD/gold")
    ax.set_ylabel("wealth / initial (log scale)")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig("reports/phase5.png", dpi=120)
    print("\n".join(lines[:20]))
    print("\nwrote reports/phase5_backtest.md, phase5.png, phase5_equity.csv")


if __name__ == "__main__":
    main()
