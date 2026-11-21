# M10 pre-registration — coin premium mean-reversion (written before any test)

**Written:** 2026-11-18, before any simulation of this rule.
**Status:** FROZEN. New line, opened after M9 (gold trend) failed its own gate.
**Evidence motivating it:** `reports/M7c_bubble_predictability.md` measured
gross ~3.1% per 10-day signal at `|z|>1` with OOS sign preserved — the first
signal in this project with gross return clearly above the 1.25% cost.

## 1. Question

Can a low-frequency switch between Emami coin and gold, driven only by the
coin's premium z-score, beat holding gold **net of the project's real cost**?

## 2. Data — fixed, no new download

`data/raw/iran_market_daily.parquet`, 1,777 rows, columns:
`usd_irr_close`, `gold_ounce_usd_close`, `coin_emami_irr_close`,
`gold_24k_irr_close`, `timestamp`. Gold benchmark is `gold_24k_irr_close`
from the SAME file, so no date alignment is needed.

Windows: **FULL** (all rows) and **OOS-2025** (`timestamp >= 2025-01-01`),
both with the expanding z warm-up taken from earlier rows only. Rows with NaN
in any required column are dropped before indexing; the dropped count is
reported in the output.

## 3. Rule — fixed

Gold content per coin is fixed at **7.3197 g** fine gold (CBI specification,
not independently verified in this environment; M7b showed a ±5% content error
scales levels but not episode counts).

```
intrinsic_t = gold_ounce_usd_close_t × usd_irr_close_t × 7.3197 / 31.1035
bubble_t    = coin_emami_irr_close_t / intrinsic_t − 1
z_t         = (bubble_t − mean(bubble_{0:t−1})) / std(bubble_{0:t−1})
```

Warm-up: first **250** rows produce no decision; no parameter is fitted on
them beyond the expanding statistics themselves.

Decision grid: `t = 250, 260, 270, ...` (10-session blocks, non-overlapping).
At each decision:

- if `z_t < −1.0`: hold **Emami coin** until `t+10`;
- otherwise: hold **gold 24k** until `t+10`.

No shorting, no leverage, no cash leg. Position applies from close `t` to
close `t+10` (same convention as M7c; disclosed as optimistic versus next-open
execution).

**Cost:** each change of held asset costs `0.625%` (half exit, half entry);
a full coin→gold→coin cycle costs 1.25%, matching `configs/frozen_rule.yaml`.

Bahar coin with the same rule is a **diagnostic only**, never the primary
adoption candidate.

## 4. Metrics and gate — fixed

| metric | definition |
|---|---|
| `terminal_gold_wealth` | portfolio value divided by gold24k buy-and-hold |
| `cagr_vs_gold` | annualised relative CAGR, 240 sessions/yr |
| `max_drawdown` | worst drawdown of portfolio/gold |
| `switches` | changes between coin and gold |
| `switches_per_year` | switches × 240 / evaluated sessions |

**PASS requires ALL:**

1. `cagr_vs_gold > +0.02` in FULL and OOS-2025;
2. `max_drawdown > −0.20` in FULL;
3. `switches_per_year < 12` in FULL;
4. all trials appended to `reports/trial_registry.jsonl` with
   `source="m10_coin_premium"`.

If the primary fails, the line closes. Diagnostics cannot be promoted after
the fact; a Bahar result would need its own fresh pre-registration.

## 5. Known failure modes (declared now)

- The premium level has no stable mean; an expanding z may still drift.
- Bazaar quote bounce may create apparent reversion (M7c §4); the 10-day hold
  and non-overlapping grid are chosen to reduce, not eliminate, this.
- Coin bid/ask may exceed the 1.25% assumption; if so the PASS is not real.
- Only 250 design signals exist in some years; a PASS with <30 switches is
  statistically weak and must be reported as such, not as a discovery.
