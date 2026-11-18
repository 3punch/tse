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

## What is next

Ideas 3 and 4 from the Kaggle report (metric-aligned training and periodic
refit / regime switching) are **not implemented yet**. Any future result must
use these purged folds and must keep the audit labels honest.

Full suite after these two changes: **261 passed**.
