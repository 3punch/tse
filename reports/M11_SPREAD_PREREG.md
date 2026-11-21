# M11 pre-registration — 18k/24k gold spread timing (written before any test)

**Written:** 2026-11-21, before any simulation of this rule.
**Status:** FROZEN. New line after M9 (gold trend) and M10 (coin premium) both
failed their fixed gates. It uses a different price pair from M10 and does not
reuse M10's coin premium series.

## 1. Question

Can mean reversion in the **18k/24k gold price ratio** beat holding 24k gold,
net of the project's real cost? This asks whether jewelry-gold pricing
temporarily disconnects from investment-gold pricing and then reverts.

## 2. Data — fixed

`data/raw/iran_market_daily.parquet`, columns `timestamp`,
`gold_18k_irr_close`, `gold_24k_irr_close`. Rows with NaN in either column are
dropped; the count is reported. Windows FULL and OOS-2025 (`timestamp >=
2025-01-01`), with expanding statistics taken from earlier rows only.

## 3. Rule — fixed

```
ratio_t = gold_18k_irr_close_t / gold_24k_irr_close_t
z_t     = (ratio_t − mean(ratio_{0:t−1})) / std(ratio_{0:t−1})
```

Warm-up 250 rows. Decision grid `t = 250, 260, ...`; hold 10 rows,
non-overlapping.

- if `z_t < −1.0`: hold **gold 18k** until `t+10`;
- otherwise: hold **gold 24k** until `t+10`.

No shorting, no leverage. Same close-to-close convention and cost assumption
as M10: each asset change costs `cost_rt/2 = 0.625%`, so a full round trip
costs 1.25%.

## 4. Gate — fixed

PASS requires ALL of:

1. `cagr_vs_gold > +0.02` in FULL and OOS-2025;
2. `max_drawdown > −0.20` in FULL;
3. `switches_per_year < 12` in FULL;
4. trial appended to `reports/trial_registry.jsonl` with
   `source="m11_gold_spread"`.

FAIL closes the line. No threshold or hold sweep is permitted afterwards.

## 5. Declared failure modes

- 18k and 24k may be so tightly linked that the spread is mostly quote noise.
- A persistent structural shift in jewelry premium would break an expanding-z
  mean-reversion assumption.
- Transaction costs in jewelry gold may exceed 1.25%; a PASS would still need
  an execution study before any use.
