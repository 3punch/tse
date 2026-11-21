# M9 — gold-trend timing verdict

Pre-registration sha256: `477e6c4418605ecd50a477f611df8b7717bec37dca2c84c1287e716830594013`
Trial registry rows after run: `206`

**Verdict: FAIL**

Gate (fixed before the run): cagr_vs_gold > +2% in FULL and OOS-2025,
max_drawdown > -20%, switches/year < 12. Diagnostics (120/200) cannot
be adopted without a Bonferroni adjustment for 3 comparisons.

| lookback | window | sessions | terminal/gold | CAGR vs gold | max DD | switches/yr |
|---:|---|---:|---:|---:|---:|---:|
| 60 | FULL | 1953 | 0.325 | -0.1292 | -0.717 | 9.59 |
| 60 | OOS-2025 | 399 | 0.638 | -0.2366 | -0.366 | 12.03 |
| 120 | FULL | 1953 | 0.690 | -0.0445 | -0.359 | 2.70 |
| 120 | OOS-2025 | 399 | 1.000 | +0.0000 | +0.000 | 0.00 |
| 200 | FULL | 1953 | 0.659 | -0.0500 | -0.424 | 4.67 |
| 200 | OOS-2025 | 399 | 1.000 | +0.0000 | +0.000 | 0.00 |

Every row above is research / UNVALIDATED. No live order is placed.
