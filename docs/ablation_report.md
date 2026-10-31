# Ablation + cost-aware re-test

Run 2026-10-19/20. Same 16 purged folds, same seed (42), same Optuna budget (25 trials).
Phase 2 was **not** re-run; `news_daily.parquet` is unchanged.

---

## 1. Ablation — what the leakage features were actually doing

The brief said drop `j_month`, `j_day`, `days_to_j_month_end`, `news_count` and
"any `news_*` that is 0 for 2021-2024", but also "keep other news sentiment
columns, zero-filled". **Every** news column is zero before 2025 (0% coverage
2021-2024, 33% in 2025), so the two instructions conflict. Both readings were
trained:

| model | features dropped | n features |
|---|---|---|
| `orig` | none | 36 |
| `A1` literal | calendar + news count/volume (`news_count`, `news_views`, `*_mkt`), sentiment kept zero-filled | 28 |
| `A2` clean | calendar + **all** news columns | 22 |

### Headline metrics

| model | F1 | Precision | AUC | IC | Δ vs orig |
|---|---|---|---|---|---|
| `orig` | 0.301 | 0.394 | 0.582 | 0.131 | — |
| `A1` | 0.269 | 0.438 | 0.581 | 0.128 | F1 −0.032, P +0.044, IC −0.003 |
| `A2` | 0.275 | **0.445** | **0.600** | **0.159** | F1 −0.026, P +0.051, AUC +0.018, **IC +0.028** |

### IC by year

| model | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|
| `orig` | 0.179 | 0.085 | 0.226 | 0.103 | 0.205 |
| `A1` | 0.091 | 0.118 | 0.244 | 0.095 | 0.182 |
| `A2` | 0.091 | 0.117 | 0.244 | **0.153** | **0.196** |

### Top-10 importance

`A2` (the clean model):

| feature | importance |
|---|---|
| `ret_vs_gold` | 14.77 |
| `mom_5d_vs_gold` | 11.16 |
| `ret_vs_usd` | 9.47 |
| `mom_20d_vs_gold` | 7.74 |
| `weekday` | 7.65 |
| `ret_1d` | 5.73 |
| `turnover_rial` | 5.71 |
| `ret_vs_index` | 5.23 |
| `vol_ratio_20d` | 4.28 |
| `dist_to_up_limit` | 4.07 |

`orig` for comparison: `j_month` 15.3, `j_day` 10.0, `days_to_j_month_end` 9.7,
`news_count_mkt` 7.6, `news_impact_mean_mkt` 7.3, `ret_vs_gold` 4.9.

### What this means

1. **The calendar was inflating F1, not the ranking.** Removing it drops F1
   0.301 → 0.269 but *raises* precision 0.394 → 0.438 while AUC and IC barely
   move (0.582/0.581, 0.131/0.128). F1 at a fixed 0.5 threshold rewards a model
   that predicts the base rate; precision rewards one that picks. The calendar
   was doing the former.
2. **The news features were a period flag.** In `A1` they immediately became the
   top three (13.0 / 12.3 / 11.2) — the model reading "this is 2025" off
   `news_* > 0`, exactly as predicted. Removing them (`A2`) *raised* IC from
   0.128 to **0.159**, the best of the three, and lifted 2025 IC from 0.095 to
   0.153. The sentiment was noise; the price/volatility features carry the edge.
3. **The edge survives the ablation.** IC is positive in all five years for all
   three models, so it is not a calendar artifact and not a 2025 artifact.
4. `weekday` is still in the model (7.65). It is calendar-ish, but it is a
   within-week effect rather than a period proxy; it was not in the drop list.
   Worth testing separately.

**Recommendation: use `A2`.** It has the highest IC, the highest AUC, the best
precision and the fewest features.

---

## 2. Cost analysis

Cost model: 0.8% fee + 0.5% slippage per leg = 1.3% one way. One-way turnover is
`|Δw|/2`, so **cost drag = one-way turnover × 2.6%**.

### a) Turnover and drag

| model | variant | trades | one-way turnover / yr | cost drag (total, 4.16 y) | cost / yr |
|---|---|---|---|---|---|
| orig | baseline | 167 | 17.13 | 185.3% | 44.5% |
| orig | filtered | 151 | 14.83 | 160.5% | 38.6% |
| orig | low_turnover | 125 | 13.23 | 143.2% | 34.4% |
| A1 | baseline | 167 | 17.63 | 190.8% | 45.9% |
| A1 | filtered | 148 | 13.79 | 149.2% | 35.9% |
| A1 | low_turnover | 109 | 11.46 | 124.1% | 29.8% |
| A2 | baseline | 174 | 19.09 | 206.6% | 49.7% |
| A2 | filtered | 156 | 15.19 | 164.4% | 39.5% |
| A2 | low_turnover | 121 | 12.67 | 137.1% | 33.0% |

### b) Three allocation rules

| model | variant | trades | CAGR vs rial | gold CAGR | Sharpe | MaxDD (gold) | terminal gold |
|---|---|---|---|---|---|---|---|
| orig | baseline | 167 | −33.3% | +104.8% | −1.00 | −99.1% | 0.0094 |
| orig | filtered | 151 | −32.5% | +104.8% | −0.94 | −99.2% | 0.0098 |
| orig | low_turnover | 125 | **−8.2%** | +104.8% | −0.44 | −96.8% | **0.0355** |
| A1 | baseline | 167 | −24.3% | +104.8% | −0.65 | −98.6% | 0.0159 |
| A1 | filtered | 148 | −36.4% | +104.8% | −0.74 | −99.3% | 0.0077 |
| A1 | low_turnover | 109 | −15.3% | +104.8% | −0.37 | −98.0% | 0.0254 |
| **A2** | **baseline** | 174 | **−9.5%** | +104.8% | **−0.32** | −96.9% | **0.0334** |
| A2 | filtered | 156 | −33.8% | +104.8% | −0.71 | −99.1% | 0.0091 |
| A2 | low_turnover | 121 | −15.4% | +104.8% | −0.37 | −98.0% | 0.0251 |

Chart: `reports/ablation_equity.png` (A2, three rules, log scale vs the flat
gold line at 1.0).

### c) Is it the costs or the hurdle?

`A2` baseline re-run with **zero** costs (`reports/ablation_backtests_zero_cost.csv`):

| variant | gross CAGR | gross Sharpe | terminal gold |
|---|---|---|---|
| baseline | **+49.4%** | **+1.40** | 0.269 |
| filtered | −1.0% | −0.02 | 0.048 |
| low_turnover | +18.3% | +0.38 | 0.102 |

So the decomposition is:

| line | per year |
|---|---|
| gross alpha of the model | **+49.4%** |
| cost drag (19.1 rotations × 2.6%) | **−49.7%** |
| net | **−9.5%** |
| gold hurdle | **+104.8%** |

**The gross edge is real — Sharpe 1.40 before costs — and it is consumed almost
exactly by the specified frictions.** The strategy sits precisely at its
break-even turnover: at +49.4% gross it can afford 49.4 / 2.6 ≈ 19.0 rotations a
year, and it takes 19.09. That is not a tuning accident worth celebrating; it
means any increase in turnover turns the book negative, and the current setting
has no margin.

**But costs are not the binding constraint.** Even at zero cost, +49.4%/yr is
less than half of gold's +104.8%/yr — terminal gold wealth 0.269, a 73% loss in
the numeraire. No cost reduction, threshold or rebalance frequency closes that
gap. It needs gross alpha above +105%/yr.

### d) The filtered variant is a trap

Raising the entry threshold to 0.60 makes every model **worse**
(A2: −9.5% → −33.8%; zero-cost: +49.4% → −1.0%). The probability is not
calibrated on that scale: precision is 0.44 at 0.5, and the 0.50–0.60 band holds
good names, not marginal ones. Do not add a 0.60 gate.

---

## 3. Answers to the brief

| question | answer |
|---|---|
| Does removing leakage hurt? | No. IC 0.131 → **0.159** (`A2`); F1 falls because F1 was measuring base-rate prediction |
| Turnover per year | 11.5–19.1 one-way rotations |
| Cost drag | 124–207% of starting capital over 4.16 y (30–50% per year) |
| Best rule | `A2` baseline (daily, min hold 5) at terminal gold 0.0334; `orig` low-turnover 0.0355 |
| CAGR vs gold | −9.5% vs **+104.8%** at best |
| Is the edge real? | Yes, gross: +49.4%/yr, Sharpe 1.40, IC 0.159, positive every year |
| Can it beat gold? | **No.** Gross alpha would have to exceed +105%/yr |

---

## 4. Files

| what | path |
|---|---|
| `A1` model / predictions | `models/catboost_A1.cbm`, `data/processed/oos_proba_A1.parquet` |
| `A2` model / predictions | `models/catboost_A2.cbm`, `data/processed/oos_proba_A2.parquet` |
| Metrics per model | `reports/ablation_metrics_{A1,A2}.json` |
| Importance | `reports/ablation_importance_{A1,A2}.csv` |
| Backtest table | `reports/ablation_backtests.csv` |
| Zero-cost table | `reports/ablation_backtests_zero_cost.csv` |
| Chart | `reports/ablation_equity.png` |
| Training logs | `reports/ablation_{A1,A2}.log` |
