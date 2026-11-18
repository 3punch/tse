# Kaggle-inspired experiments — measured results

Date: 2026-11-18. These are research notes, not trade advice. Nothing here
changes the project's final verdict ("no system beats gold") unless a future
pre-registered test provides much stronger evidence.

## Idea 1 — cross-sectional market-state tilt

Implementation: `live/benchmark.py::compute(..., market_state=True)` adds an
opt-in `xs_momentum` arm. It uses only same-session cross-sectional summaries:
universe mean 5-session return, share of positive names, and ranked 20-session
volatility. Default output remains byte-identical (asserted in tests).

Reproduce:

```bash
PYTHONPATH=src python - <<'PY'
from live import benchmark
p,g,q = benchmark._data()
for w in ['1y','3y','5y','all']:
    base = benchmark.compute(p,g,q,window=w)
    xs = benchmark.compute(p,g,q,window=w,market_state=True)
    b = next(a for a in base['arms'] if a['id']=='momentum_top1')
    x = next(a for a in xs['arms'] if a['id']=='xs_momentum')
    print(w, b['cagr_vs_gold'], x['cagr_vs_gold'])
PY
```

Measured (CAGR vs gold, `settings` preset):

| window | momentum | xs_momentum | difference |
|---|---:|---:|---:|
| 1y | -0.2185 | -0.2185 | +0.0000 |
| 3y | -0.2041 | -0.2041 | +0.0000 |
| 5y | -0.1790 | -0.1732 | +0.0058 |
| all | -0.1790 | -0.1732 | +0.0058 |

Measured with frozen parameters (cost 1.25%, cadence 3, sleeve 1.0):

| window | momentum | xs_momentum | difference |
|---|---:|---:|---:|
| 1y | -0.5507 | -0.5630 | -0.0123 |
| 3y | -0.6851 | -0.6844 | +0.0007 |
| all | -0.7668 | -0.7688 | -0.0020 |

Decision counts: 96 rebalance dates, only **1** decision changed
(2023-06-12: وبملت → فارس). The +0.0058 in the 5y window is therefore one bet,
not a stable effect. **Verdict: do not adopt.** The arm stays opt-in and
`UNVALIDATED` for inspection only.

## Idea 2 — purge + embargo in walk-forward

Implementation: `live/validation.py::walk_forward_folds`. A fold's training
range ends `horizon + embargo` sessions before its test block. On the real
panel (1,256 sessions) with 5 splits, `train_fraction=0.6`, `horizon=3`,
`embargo=2`:

- first fold: train `[0, 749)`, test `[754, 854)` — 5 sessions purged;
- 5 disjoint folds, expanding training window;
- no train/test overlap (asserted in `tests/test_validation.py`).

This does not create a new return number by itself; it removes the label
overlap that would otherwise make a future CV score optimistic. It is a
methodological fix, not evidence of alpha.

## Literature proposal — partial adjustment / buy-hold band

Implemented as `compute(..., hysteresis=True, hysteresis_top_k=k,
hysteresis_margin=m)`: the incumbent is kept while it remains in top-k and the
best challenger leads by no more than `m`. The score is the ORIGINAL momentum
score; only execution changes. Opt-in arm `hysteresis_top1`, always
`UNVALIDATED`. Default arms are byte-identical.

A small grid was run over `k ∈ {3,5,8,10,20}` and
`m ∈ {0.002,0.005,0.01,0.05,0.1,0.2,0.5}` across all four windows and both
presets (200 trials recorded in `reports/trial_registry.jsonl`).

Representative result (`k=5, m=0.005`): identical to baseline in every window
and preset — the margin was far too small relative to rank-percentage steps.
Wider bands did change decisions, e.g. `k=20, m=0.5` in settings/5y moved CAGR
from -0.1790 to -0.1548, but in frozen/5y it moved from -0.7668 to -0.8023 and
trade count even rose from 311 to 313.

- Maximum trade reduction anywhere in the grid: **3 trades** (frozen/5y).
- Strict gate (`|cagr_vs_gold| < 0.02` AND `max_drawdown > -0.10`) passed:
  **0 configurations**.
- **Verdict: do not adopt.** The literature's "change execution before signal"
  lesson did not rescue a top-1 price/volume rule on this 20-name universe.

### Trial registry

`live/trials.py` appends every configuration to
`reports/trial_registry.jsonl` (env `TSE_TRIAL_LOG` overrides). Each row has
`trial_no`, UTC timestamp, hypothesis, params, metrics, `status=research` and
a source. NaN/inf is rejected; a caller cannot promote a trial to `verdict`.
Read-only API: `GET /api/trials`. **The registry now has 200 rows** — useful
in itself: the search cost is visible instead of hidden.

## What is next

Idea 3 (metric-aligned training) and idea 4 (periodic refit / regime switch)
are **not implemented yet**. Any future result must use the purged folds, the
trial registry, and the strict accept gate.

Full suite after implemented ideas: **269 passed**.
