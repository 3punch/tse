# Pre-registration — does regime detection save the stock line?

**Written:** 2026-11-10, before `scripts/regime_test.py` was run for the first time.
**Status:** FROZEN. No parameter below may change after the first run.
**Author's prior:** negative. The point of running it is that the hypothesis was
never actually tested, and the whole "gold only" conclusion rests on an untested
assumption.

---

## 1. The hypothesis, stated so it can fail

Every strategy tested in this project was evaluated **pooled across all market
regimes**. `reports/AFML_TSE_PLAYBOOK.md` §5.2 asserts that a long-only stock book
bleeds in a gold-led regime and can win in a stock-led regime, but the detector was
written and never run. So:

> **H1:** Conditioning the stock allocation on a detected market regime produces a
> higher return than the same allocation applied unconditionally, and higher than
> holding gold.

H1 is false if either half fails: (a) the conditional arm does not beat the
unconditional arm, or (b) it does not beat gold.

## 2. Data — fixed, no substitutions

| input | file | column |
|---|---|---|
| 20-stock daily panel | `data/processed/panel_v2.parquet` | `session_date`, `symbol`, `open`, `close` |
| gold numeraire | `data/raw/gold_daily.csv` | `date`, `gold_irr` |
| h3 out-of-sample score | `data/processed/oos_proba_h3.parquet` | `session_date`, `symbol`, `proba` |

The gold series is the one used by every prior report in this project (83.4% CAGR),
so results stay comparable. It is **not** re-sourced.

**Test window:** the intersection of sessions with a non-null h3 probability and
gold availability. Measured at freeze time: **960 sessions, 2022-04-18 → 2026-07-25**.
No session is added or dropped by hand.

**The market index does not exist in this dataset.** The equal-weight 20-stock
basket is used as the index proxy. This is disclosed as a limitation: it is the same
universe the strategy trades, so the regime detector and the strategy share a
universe. That biases *toward* finding a regime effect, not against it.

## 3. Regime definition — copied verbatim from the playbook, no tuning

```
window     = 60 sessions
trend_thr  = 0.10          (10% cumulative log return over the window)

lr_gold    = diff(log(gold))
lr_idx     = diff(log(equal_weight_basket))

ret_gold   = rolling_sum(lr_gold, 60)
ret_idx    = rolling_sum(lr_idx,  60)

regime = "gold_led"   if ret_gold > 0.10 and ret_gold > ret_idx
       = "stock_led"  if ret_idx  > 0.10 and ret_idx  > ret_gold
       = "flat"       otherwise
```

All inputs at session *t* use data through the close of *t*. The label is applied to
the decision made at the close of *t* and executed at the open of *t+1*.

**No threshold is swept.** 60 and 0.10 are the playbook's values, written there
before this test existed.

## 4. The two arms — this is the whole experiment

Both arms share everything except one line: the regime filter.

| | R0 — control | R1 — treatment |
|---|---|---|
| position size | 100% in one asset | 100% in one asset |
| gate on stock | `proba >= 90th pct of all prior probas` | same |
| **regime filter** | **none** | **stock allowed only when regime == "stock_led"** |
| when filter blocks | — | hold gold |
| re-decide | every 3 sessions | every 3 sessions |
| execution | next session's open | next session's open |
| cost | 1.25% + slippage per switch | same |

R0 is not a straw man. It is the unconditional version of the identical rule, so
`R1 − R0` isolates the regime effect and nothing else.

**Why every 3 sessions:** `reports/allocator_design.md` established that daily
re-decision costs 207%/yr in tolls at 51+ switches. Three sessions is the model's
own label horizon and the fastest frequency the cost arithmetic permits.

**No maximum holding period.** A position exits when the gate fails, when the
regime turns off, or when a different name clears the gate.

## 5. Cost and accounting

- **Position size: 100% of the book in one asset** — either the chosen stock or
  gold. Not a 30% sleeve. The question is "which asset should the money be in",
  so a sleeve would dilute the very effect being measured. This matches
  `reports/allocator_design.md`, which rotated the full book.
- Round trip **1.25%** (`configs/frozen_rule.yaml`, main case), charged once per
  switch on the full book. Stress at 2.6% is reported but does not change the
  verdict.
- **Slippage is charged on top**, using the identical formula already in
  `scripts/m5_engine.py` (`SLIP_BASE = 5e-4`, `SLIP_RANGE = 0.25`,
  `PARTICIPATION = 0.20`, `range_pct` from the panel). At the median range of
  2.93% this is ~20bp per leg. Total round trip therefore lands near **1.64%**,
  which is exactly the break-even figure in `reports/M6_edge_diagnosis.md` §1c.
  *(Correction made before the first run: an earlier draft of this section said
  slippage was not charged. It is, because M5 charges it and comparability
  matters more than convenience.)*
- All returns are **in gold units**: `(1 + r_strategy) / (1 + r_gold) − 1`.
- No leverage, no shorting.
- Entry at the **open of the session after the decision**, exit at the open of
  the session after the exit decision. No same-bar fills.

## 6. Metrics reported

Annualised excess vs gold, per-calendar-year excess, hit rate (share of sessions
where the strategy's excess is positive), MaxDD in gold units, switches per year,
and the regime label counts. Bootstrap CI on the annualised excess, 1,000
resamples, block length 20 sessions.

## 7. Pass criteria — fixed now, all four required

| # | criterion | threshold |
|---|---|---|
| 1 | R1 annualised excess vs gold | **> +3.0%/yr** |
| 2 | R1 − R0 annualised | **> +2.0%/yr** |
| 3 | years with positive excess | **>= 4 of 6** |
| 4 | MaxDD in gold units | **< 35%** |
| 5 | switches per year | **< 25** |

Verdict is **CONFIRMED** only if all five pass. Anything else is **NOT CONFIRMED**,
and the report must say which criterion failed.

## 8. What would make this a false positive

Stated before running, so it cannot be rationalised afterwards:

1. **The regime label is contemporaneous with the return it "predicts."** A
   60-session window ending at *t* overlaps the holding period only forward, so
   this is not leakage — but a slow-moving label on a trending series will look
   predictive purely because gold trends. The R0 control exists to catch exactly
   this: if R0 is also strongly positive, the regime is not doing the work.
2. **Few regime flips.** If `stock_led` occurs in fewer than 10% of sessions, the
   result is a handful of trades and cannot be distinguished from luck.
3. **One year carries it.** If a single calendar year supplies more than 60% of the
   total excess, criterion 3 is meaningless and must be reported as such.

## 9. Files this will produce

- `scripts/regime_test.py` — detector + both arms + report
- `reports/regime_test.md` — verdict
- `reports/regime_test/` — per-year table, daily equity, regime series
