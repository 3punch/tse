"""Run the whole research chain and print one honest report.

    python scripts/run_demo.py

Everything here is a RE-RUN of stored artefacts: the h3 model's walk-forward
predictions and the daily panel. Nothing is retrained, so it finishes in about a
minute and reproduces the numbers in docs/KEY_NUMBERS.md exactly.

Sections
  1  environment and data
  2  the benchmarks (what we had to beat)
  3  the decomposition: skill vs universe drag
  4  the baseline strategy, net of real execution costs
  5  verdict
"""

from __future__ import annotations

import sys
import time
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
sys.path.insert(0, "scripts")

import m5_engine as eng          # noqa: E402
from m5_eval import decisions_from_scores, COST_MAIN, COST_STRESS, Q, SLEEVE  # noqa: E402

TDY = 240.0
BAR = "=" * 74


def header(n: str, title: str) -> None:
    print(f"\n{BAR}\n{n}  {title}\n{BAR}")


def check(label: str, got: float, want: float, tol: float, unit: str = "%") -> str:
    """PASS if the re-run matches the published figure within tolerance."""
    ok = abs(got - want) <= tol
    return (f"  {'PASS' if ok else 'FAIL'}  {label:34s} "
            f"{got:>8.2f}{unit}  (published {want:+.2f}{unit})")


def main() -> None:
    t0 = time.time()

    # ---------------------------------------------------------------- 1
    header("1", "ENVIRONMENT AND DATA")
    print(f"  python      {sys.version.split()[0]}")
    print(f"  pandas      {pd.__version__}   numpy {np.__version__}")

    panel = eng.build_panel()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"])
    gold = (gold.set_index("date")["gold_irr"]
            .sort_index().pipe(lambda s: s[~s.index.duplicated()]))

    sessions = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    dev = sessions[sessions < eng.HOLDOUT_START]
    hold = sessions[sessions >= eng.HOLDOUT_START]

    print(f"  panel       {len(panel):,} symbol-days · {panel.symbol.nunique()} symbols")
    print(f"  sessions    {len(sessions):,}  "
          f"({sessions[0].date()} → {sessions[-1].date()})")
    print(f"  dev         {len(dev):,} sessions (pre-2026)")
    print(f"  holdout     {len(hold):,} sessions (2026, spent — reported, never used)")

    # The model's own feature count, not the panel's column count: panel_v2 holds
    # raw bars, the 22 features are engineered in phase1 and stored separately.
    try:
        import json
        n_feat = json.load(open("reports/m3_metrics_h3.json"))["n_features"]
        print(f"  features    {n_feat} (engineered, features_stage1.parquet)")
    except Exception:
        print("  features    see data/processed/features_stage1.parquet")

    # ---------------------------------------------------------------- 2
    header("2", "THE BENCHMARK — what any strategy had to beat")
    px = panel.pivot(index="session_date", columns="symbol", values="close").sort_index()
    ew = px.pct_change().mean(axis=1)
    g_ret = gold.reindex(ew.index).ffill().pct_change()
    both = pd.DataFrame({"ew": ew, "gold": g_ret}).dropna()
    yrs = len(both) / TDY

    g_mult = float((1 + both.gold).prod())
    e_mult = float((1 + both.ew).prod())
    print(f"  gold 18k       {g_mult:8.2f}x   {g_mult ** (1 / yrs) - 1:+7.1%}/yr")
    print(f"  EW 20 stocks   {e_mult:8.2f}x   {e_mult ** (1 / yrs) - 1:+7.1%}/yr")
    print(f"  over {yrs:.1f} years, the universe turned 1 rial into "
          f"{e_mult:.2f} while gold turned it into {g_mult:.2f}")
    print("\n  year by year (stocks minus gold):")
    for y, g in both.groupby(both.index.year):
        s = float((1 + g.ew).prod() - 1)
        gg = float((1 + g.gold).prod() - 1)
        flag = "  <-- stocks won" if s > gg else ""
        print(f"    {y}   stocks {s:+7.1%}   gold {gg:+7.1%}   diff {s - gg:+7.1%}{flag}")

    # ---------------------------------------------------------------- 3
    header("3", "THE DECOMPOSITION — is there skill, and does it survive?")
    proba = pd.read_parquet("data/processed/oos_proba_h3.parquet")
    proba["session_date"] = pd.to_datetime(proba["session_date"])
    proba["year"] = proba["session_date"].dt.year
    proba["score"] = eng.walk_forward_isotonic(proba)
    d = proba[proba["session_date"].isin(dev)].dropna(subset=["score"])

    import m6_analysis as m6
    fw = m6.forward_rel(panel, gold, sessions, 3)
    top1, ewu = [], []
    for s, g in d.groupby("session_date"):
        if s not in fw.index:
            continue
        v = fw.loc[s].dropna()
        if len(v) < 10:
            continue
        pick = g.sort_values("score", ascending=False).iloc[0]["symbol"]
        if pick not in v.index:
            continue
        top1.append(float(v[pick]))
        ewu.append(float(v.mean()))
    top1, ewu = np.array(top1), np.array(ewu)

    # Session-block bootstrap (block=5) — the same estimator the published
    # figures used, so the t-stats and CIs are directly comparable.
    def stats(x):
        m, se, lo, hi = m6.block_t(np.asarray(x))
        return m, (m / se if se else np.nan), lo, hi

    m_sel, t_sel, lo_sel, hi_sel = stats(top1 - ewu)
    m_drag, t_drag, lo_drag, hi_drag = stats(ewu)
    m_net, t_net, lo_net, hi_net = stats(top1)

    print(f"  sample: {len(top1):,} decision sessions, 3-session forward, dev only")
    print(f"  estimator: session-block bootstrap, block = 5, 2000 draws\n")
    print(f"  {'component':34s}{'mean':>9s}{'t':>7s}{'90% CI':>22s}")
    print(f"  {'Top-1 vs equal-weight universe':34s}{m_sel:>8.3%}{t_sel:>7.2f}"
          f"{f'[{lo_sel:+.2%}, {hi_sel:+.2%}]':>22s}")
    print(f"  {'universe vs gold':34s}{m_drag:>8.3%}{t_drag:>7.2f}"
          f"{f'[{lo_drag:+.2%}, {hi_drag:+.2%}]':>22s}")
    print(f"  {'= Top-1 vs gold':34s}{m_net:>8.3%}{t_net:>7.2f}"
          f"{f'[{lo_net:+.2%}, {hi_net:+.2%}]':>22s}")
    print(f"\n  identity check: {m_sel:.4%} + ({m_drag:.4%}) = {m_sel + m_drag:.4%}")

    # 1.496% is the break-even gross needed at participation 0.10 — the figure
    # docs/ quotes when it says the edge is "2.6x short". 1.25% is commission only.
    TOLL = 0.01496
    print("\n  the toll:")
    print(f"    commission only, round trip   {COST_MAIN:.2%}")
    print(f"    with slippage (break-even)    {TOLL:.3%}")
    print(f"    selection edge                {m_sel:.3%}  "
          f"-> covers {m_sel / TOLL:.0%} of the toll, {TOLL / m_sel:.1f}x short")

    # ---------------------------------------------------------------- 4
    header("4", "THE BASELINE STRATEGY, net of real execution costs")
    dec = decisions_from_scores(d, sessions, dev, "score", Q, "topq")
    picked = int(pd.Series(dec).notna().sum())
    print(f"  rule: Top-1 when score > the 90th percentile of all prior scores,")
    print(f"        decided every 10th session, entry at the NEXT open,")
    print(f"        {SLEEVE:.0%} sleeve, the rest in gold, limit-up open = no fill")
    print(f"  decisions {len(dec)}  of which {picked} produced a position\n")

    periods = eng.build_periods(pd.Series(dec), panel, sessions)
    eq = eng.simulate(periods, panel, gold, sessions, SLEEVE, COST_MAIN)
    # Simulate over the full calendar (positions may span the dev boundary),
    # then measure on DEV ONLY — exactly as m5_eval does. Skipping this slice
    # silently leaks 2026 into the "dev" result.
    eq = eq[eq["session_date"].isin(dev)].reset_index(drop=True)
    ret = eq["ret_rel"].to_numpy()

    # ret_rel is GOLD-RELATIVE, so it is an excess return, not an absolute one.
    # Absolute wealth = relative wealth x gold wealth.
    n = len(ret)
    mult_rel = float((1 + ret).prod())
    g_dev = gold.reindex(eq["session_date"]).ffill()
    mult_gold = float(g_dev.iloc[-1] / g_dev.iloc[0])
    mult_abs = mult_rel * mult_gold
    ex_cagr = mult_rel ** (TDY / n) - 1
    abs_cagr = mult_abs ** (TDY / n) - 1
    g_cagr = mult_gold ** (TDY / n) - 1
    wealth = pd.Series((1 + ret).cumprod())
    dd = float((wealth / wealth.cummax() - 1).min())
    lo, hi = eng.block_bootstrap_ci(ret)
    filled = int(eq.attrs.get("filled", 0))
    blocked = int(eq.attrs.get("blocked", 0))

    print(f"  measured on {n:,} dev sessions\n")
    print(f"  {'':26s}{'strategy':>11s}{'gold':>10s}{'excess':>10s}")
    print(f"  {'CAGR':26s}{abs_cagr:>10.1%}{g_cagr:>10.1%}{abs_cagr - g_cagr:>+10.1%}")
    print(f"  {'terminal multiple':26s}{mult_abs:>10.3f}x{mult_gold:>9.2f}x")
    print(f"  {'max drawdown (relative)':26s}{dd:>11.1%}")
    print(f"  {'positions filled':26s}{filled:>11d}")
    print(f"  {'blocked by limit-up open':26s}{blocked:>11d}")
    print(f"  {'annualised excess (CI)':26s}"
          f"{f'[{lo * TDY:+.1%}, {hi * TDY:+.1%}]':>11s}")
    print(f"\n  1 billion rial over {n / TDY:.1f} years:")
    print(f"    strategy  {1e9 * mult_abs:>18,.0f} rial")
    print(f"    gold      {1e9 * mult_gold:>18,.0f} rial")
    print(f"    gap       {1e9 * (mult_abs - mult_gold):>18,.0f} rial")

    # ---------------------------------------------------------------- 5
    header("5", "VERDICT")
    verdict = "PASS" if (lo * TDY > 0 and ex_cagr > 0) else "NOT PROVEN"
    print(f"  annualised excess vs gold   {ex_cagr:+.1%}")
    print(f"  CI lower bound              {lo * TDY:+.1%}"
          f"   {'>' if lo * TDY > 0 else '<='} 0")
    print(f"\n  -->  {verdict}")
    print("\n  the protocol that produced this verdict was pre-registered")
    print("  before any run: docs/M5_preregistration.md")
    print(f"\n  reproduction took {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
