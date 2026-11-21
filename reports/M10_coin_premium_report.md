# M10 — coin premium mean-reversion verdict

Pre-registration sha256: `3cff1df8e50957a06c147e0f60d5d98555e60907483f1f473e373f555a471401`
Trial registry rows after run (merged into `reports/trial_registry.jsonl`): `211`

**Verdict: FAIL**

Gate fixed before the run: cagr_vs_gold > +2% in FULL and OOS-2025,
max_drawdown > -20%, switches/year < 12. Bahar is diagnostic only;
it cannot be promoted after the fact without a fresh pre-registration.

| coin | window | decisions | terminal/gold | CAGR vs gold | max DD | switches | switches/yr |
|---|---|---:|---:|---:|---:|---:|---:|
| emami | FULL | 70 | 1.072 | +0.0241 | -0.045 | 7 | 2.40 |
| emami | OOS-2025 | 36 | 1.014 | +0.0090 | -0.055 | 5 | 3.33 |
| bahar | FULL | 69 | 0.989 | -0.0038 | -0.062 | 11 | 3.83 |
| bahar | OOS-2025 | 36 | 0.989 | -0.0073 | -0.062 | 11 | 7.33 |

The M10 rows were first written to `reports/trial_registry_m10.jsonl` because
the main registry was temporarily locked on Windows, then merged verbatim into
the main registry. No row was edited or dropped.

Every row above is research / UNVALIDATED. No live order is placed.
