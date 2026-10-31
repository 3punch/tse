# Audit — Phase 14 Results (recovered from artifacts)

**Source artifacts (measured, not inferred):**
`.cache/phase14/trackA/metrics_xgb.json`, `.cache/phase14/validation/post_battery_results.csv`,
`docs/phase14/FINAL_VERDICT.md`, `validation_report.md`, `statistical_significance_report.md`,
`cost_sensitivity_report.md`.

## 1. Recovered track metrics (from `post_battery_results.csv` + track JSONs)

| Track | Strategy | Net cum% | Ann% | MaxDD% | Sharpe | Sortino | Win% | Fees | Alpha vs bench | OOS green | Class |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A | xgb_LONG (top4) | **+518.73** | +62.92 | 93.05 | 1.049 | 1.981 | 47.4 | 2.012 | +440.16 | 3/4 | E |
| D | FLOW_TOP (k4/h5) | +343.28 | +42.91 | 94.87 | 0.868 | 1.393 | 48.4 | 2.756 | +264.71 | 4/5 | E |
| A | lgbm_LONG (top4) | +109.85 | +21.96 | 97.24 | 0.626 | 1.209 | 46.0 | 2.036 | +31.28 | 2/4 | E |
| I | EW (equal-weight) | +59.67 | +14.32 | 37.91 | 0.768 | 1.219 | 49.1 | 0.008 | −18.90 | 3/4 | D |
| I | IV (inv-vol) | +42.86 | +10.74 | 38.88 | 0.637 | 1.006 | 48.0 | 0.06 | −35.71 | 3/4 | D |
| I | HRP | +22.65 | +6.01 | 40.06 | 0.411 | 0.644 | 48.5 | 0.187 | −55.92 | 3/4 | D |
| I | MV (mean-var) | +12.10 | +3.32 | 49.13 | 0.259 | 0.368 | 48.9 | 0.324 | −66.47 | 2/4 | G |
| E | PAIRS | −1.29 | −0.46 | 10.94 | −0.094 | −0.121 | 30.6 | 0.098 | −79.86 | 2/4 | G |

Benchmark (TSE equal-weight buy-hold, same window): **+78.57% cum, Sharpe 0.843, MaxDD 38.1%** (from `metrics_xgb.json` BENCH row).

Class meanings (from `alpha_summary.md`): **E** = overfit/unstable; **D** = cost-destroyed-or-negative (trails bench); **G** = no signal.

## 2. Rank-IC actually achieved (Track A xgb, `metrics_xgb.json`)

| Year | mean_ic | IR | hit% | n |
|---|---|---|---|---|
| 2022 | 0.0301 | 0.114 | 51.7 | 240 |
| 2023 | 0.0042 | 0.013 | 50.0 | 238 |
| 2024 | 0.0387 | 0.141 | 57.0 | 237 |
| 2025 | 0.0412 | 0.144 | 53.7 | 229 |

Interpretation: mean rank-IC is **0.004–0.041** — very weak cross-sectional signal; 2023 is ~0. Runtime only 8.7s per model.

## 3. Cost sensitivity (Track D FLOW_TOP, from `cost_sensitivity_report.md`)

| cost_rt (bps) | cum% | Sharpe | MaxDD% |
|---|---|---|---|
| 0 | +1117.51 | 1.395 | 87.28 |
| 50 | +465.80 | 1.061 | 90.52 |
| 100 | +162.76 | 0.727 | 92.94 |
| **200 (break-even)** | **−43.44** | 0.059 | 96.08 |
| 300 | −87.86 | −0.609 | 98.64 |

Break-even ≈ **200 bps round-trip**. Survives at 100 bps, **fails ≥200 bps**.

## 4. Significance (from `statistical_significance_report.md`)

- xgb p(sharpe>0)=0.977, FLOW 0.957 — nominally significant.
- **BUT** bootstrap CIs are wide and include ≤0 (xgb CI 0.013–2.058; lgbm −0.436–1.639; FLOW −0.146–1.825).
- Multiple-testing caveat stated by the authors: ~30+ configs across 9 tracks; random-topk sweep max +281% means a +343% print is "~4.5sd out but inside the reachable tail given beta concentration."
- DSR/PBO **infeasible** (no archived trial grid) → nominal p-values are **UPPER bounds**.

## 5. Verdict (verbatim from `FINAL_VERDICT.md`)

> Best surviving strategy: D_FLOW_TOP — but **DEPLOYABLE? NO — class E.** Fails: maxDD>90, single-year, random overlap.
> **NO DEPLOYABLE ALPHA FOUND IN CURRENT DATA.**

Signal characterisation by the authors: "small-cap high-beta + limit-lock riding, not volume skill" and "2025 (+161%) carries; 2022 −58%."

## 6. Audit conclusion on Phase 14

- Metrics are **internally consistent** with the artifacts (CSV ↔ track JSON ↔ verdict). Nothing fabricated here.
- The **best result (+519%) is not a tradable edge**: 93% MaxDD, single-year dependence, weak rank-IC, break-even at 200bps, and reachable by random-top-k + beta concentration.
- **Missing / unsupported:** no archived trial grid (no DSR/PBO), no delisted-name survivorship control, and the backtest accounting is self-flagged "VERIFY" (see data_lineage §5). Portfolio tracks (I) all **trail** the equal-weight benchmark — construction adds no edge.
