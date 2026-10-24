# M5 — PRE-REGISTRATION (written before any M5 run)

Timestamp: 2026-10-21 18:55 Tehran. Nothing in this file was edited after results.

## Protocol facts established first

- Sessions: 1,256 total, 2021-03-27 → 2026-09-23.
- **Dev**: 1,135 sessions, 2021-03-27 → 2025-12-31 (labels resolve from 2022-04).
- **Holdout**: 121 sessions, 2026-01-01 → 2026-09-23. Not used for anything below.
- **"Interval 1171" resolved**: session index 1171 is 2026-05-19, and the previous
  session is 2026-02-28 — an **80-day closure**, inside the holdout. It is
  modelled explicitly: a position held into the closure is marked at the last
  close, the reopening print is a real P&L event, and an order whose entry
  session opens limit-up does not fill.
- Dev years available for the "≥3 of 5 years" rule: **2022, 2023, 2024, 2025**
  (four complete years, not five — the brief says five; the sample has four).

### Disclosure

Prior turns reported aggregate metrics over the full 2022-2026 period (IC by
year, overlay CAGR). 2026 was therefore **seen at aggregate level** before this
pre-registration. No threshold, horizon or lever was ever chosen using a
2026-only number, but the holdout is **not virgin** in the strict sense. It is
reported as a consistency check, not as a clean out-of-sample proof.

## The eight configs (all that will be run)

Baseline **B = M4**: h3 model (22 clean features), isotonic calibration fitted
on prior folds only, select Top-1 when its calibrated probability is in the top
10% of the calibrated distribution, 30% sleeve, bi-weekly, entry at next open.

| # | id | lever | change vs B |
|---|---|---|---|
| 1 | **B** | — | baseline |
| 2 | **L1a** | cost gate | trade only if calibrated E[excess] > 1.5 × 1.25% = 1.875%; hysteresis: no rotation if Top-1 unchanged or edge < cost |
| 3 | **L1b** | cost gate | same with k = 2.0 → 2.50% |
| 4 | **L2a** | target | YetiRank on forward **3-day** excess return over gold, same 22 features |
| 5 | **L2b** | target | YetiRank on forward **5-day** excess return over gold |
| 6 | **L3** | features | block A only: cross-sectional ranks of the top features, strength vs EW index, gold/USD 5d-20d trend and vol regime, and 5m-derived close-location, trade-count surprise, overnight gap, volume surprise |
| 7 | **L4** | stability | 5-seed ensemble of h3 (h5 dropped: 10 models would double the GPU budget; stated as a deviation) |
| 8 | **L6** | liquidity | Top-1 restricted to the top 10 of 20 by 20-day median traded value |

**L3 block B and L5 sleeve sizes are not separate configs** (the budget is 8).
L5 (20% / 50% sleeve) is reported as a sizing sensitivity on the combined
config only, because it changes no selection decision.

## Decision rule (fixed in advance)

For each lever alone vs B, on dev only:

- **Primary**: net excess return vs gold, with a session-block bootstrap CI
  (block = 5 sessions, 2,000 resamples, 90%).
- **Secondary**: rank-IC against the same realised forward excess return, and
  the point estimate in each dev year.

**Accept** a lever if the CI lower bound improves, **or** the point estimate
improves in ≥3 of the 4 dev years. Otherwise reject and say so.

## Execution model (all configs)

- Decision at close of session t; **entry at the open of t+1**.
- **Limit-up open = no fill**: if `open == hi` (within one tick) the order is
  dropped and the capital stays in gold that period.
- Slippage: 5 bps base + 25% of the bar range, as in `tse_rules`.
- Costs: **1.25% round trip** (0.37% buy + 0.88% sell) main; **2.6%** stress.
- The 80-day closure is carried as a single holding period with the reopening
  gap included; no return is invented across it.

## What would make me call it PASS

Dev net-excess CI lower bound ≥ 0 **and** holdout net excess > 0. Anything else
is NOT PROVEN. No exceptions, no "but the point estimate looked good".
