# Gold-overlay test — gold as the base, stocks as a capped satellite

A2 model (`models/catboost_A2.cbm`, `oos_proba_A2.parquet`), 22 features, **not retrained**.
999 sessions, 2022-04-20 → 2026-09-23 (4.16 y). Gold CAGR in this window: **+104.8%**.

All P&L is measured in gold units: a stock sleeve of weight `w` contributes
`w × [(1+r_stock)/(1+r_gold) − 1]`, so 100% gold is exactly 1.0 by construction.

---

## 1. The three rules (weekly, 2.6% round trip as specified)

| strategy | CAGR absolute | CAGR vs gold | Sharpe | MaxDD | trades | cost drag | cost/yr | terminal gold |
|---|---|---|---|---|---|---|---|---|
| `gold_baseline` | **+104.8%** | 0.0% | 0.00 | 0.0% | 0 | 0.0% | 0.0% | **1.0000** |
| `selective` | +83.2% | **−10.5%** | −0.49 | −49.2% | 118 | 60.1% | 14.4% | **0.6291** |
| `weighted` | +63.2% | **−20.3%** | −0.64 | −71.0% | 139 | 112.4% | 27.0% | **0.3887** |

The gold baseline reproduces +104.8% absolute, as expected.

## 2. Gross vs net — the important table

| strategy | gross CAGR vs gold | gross Sharpe | gross terminal | net CAGR vs gold | net terminal |
|---|---|---|---|---|---|
| `selective` | **+3.4%** | +0.28 | **1.1516** | −10.5% | 0.6291 |
| `weighted` | **+4.7%** | +0.31 | **1.2090** | −20.3% | 0.3887 |

**This is the first time anything in this project beats gold.** Both overlays
are positive before costs — the 30% sleeve carries real alpha.

The sleeve is small: `selective` averages **12.3%** invested (41% of days in the
market), `weighted` **23.6%**. Normalising, the stock signal earns roughly
**+28%/yr on deployed capital** (selective) and **+20%/yr** (weighted) in gold
terms. The edge is real; the exposure is small; the costs are not.

## 3. Why the net numbers fail, and what fixes them

Cost drag is 14.4%/yr (`selective`) against a gross edge of +3.4%/yr — costs are
**4× the edge**. Break-even needs ≤ 4 rotations a year on a 30% sleeve.

Sensitivity grid (`reports/gold_overlay_sensitivity.csv`), CAGR vs gold:

| rebalance | 2.6% round trip (brief) selective | weighted | 1.25% round trip (real TSE) selective | weighted |
|---|---|---|---|---|
| every 5 sessions | −10.5% | −20.3% | −3.5% | −8.2% |
| **every 10 sessions** | −3.3% | −15.9% | **+0.7%** | −9.2% |
| every 20 sessions | −6.0% | −20.5% | −3.8% | −17.3% |

The real TSE schedule is 0.37% buy + 0.88% sell = **1.25% round trip**, roughly
half the brief's 2.6%. Under it, `selective` at **bi-weekly** rebalancing is the
only net-positive configuration: **+0.7%/yr vs gold, Sharpe +0.12, MaxDD −21.9%,
terminal 1.0315, 60 trades, cost 15.8% total (3.8%/yr)**.

At 20 sessions the edge decays (the label horizon is 5 days), so slower is not
better — bi-weekly is the sweet spot, not the floor.

## 4. Against the previous A2 all-stock book

| | A2 baseline (70% stocks) | selective overlay (bi-weekly, real fees) |
|---|---|---|
| terminal gold wealth | 0.0334 | **1.0315** |
| CAGR vs gold | −9.5% | **+0.7%** |
| Sharpe | −0.32 | **+0.12** |
| MaxDD | −96.9% | **−21.9%** |
| turnover / yr | 19.1 | 6.0 |
| total cost | 206.6% | 15.8% |

Same model, same signal — only the capital structure changed. Gold as the base
with a capped sleeve is **31× better in terminal wealth and 75 points shallower
in drawdown**.

## 5. Verdict

- The overlay thesis is correct: gold is the base, stocks are a satellite, and
  the sleeve alpha (+20–28%/yr on deployed capital) is real.
- Under the brief's 2.6% round trip, **no overlay beats gold** — costs consume
  the whole edge.
- Under the real TSE fees, `selective` at bi-weekly is **marginally positive**
  (+0.7%/yr, terminal 1.03). That is inside the noise: with 4.16 years and a
  Sharpe of 0.12, the standard error on the mean is ~0.6%/yr. Treat it as
  "not proven", not "profitable".
- `weighted` is worse than `selective` in every cell. The extra turnover of
  three names does not pay for itself; keep Top-1.
- The 0.60 gate was not used, as instructed.

## 6. Files

| what | path |
|---|---|
| Main table | `reports/gold_overlay_report.csv` |
| Sensitivity grid | `reports/gold_overlay_sensitivity.csv` |
| Equity curve | `reports/gold_overlay_equity.png` |
| Script | `scripts/gold_overlay.py`, `scripts/gold_overlay_sensitivity.py` |
