# Research stop rule

Date: 2026-11-18. Decision taken by the project owner after reviewing the
Kaggle and academic literature experiments: **stop searching for a profitable
strategy on the current 20-name, price-only universe.**

**Update 2026-11-21:** the owner explicitly reopened research. Three new
pre-registered lines (M9 gold trend, M10 coin premium, M11 18k/24k spread) were
run and all failed their fixed gates. See `docs/REOPENED_RESULTS.md`. The rule
below still applies to *further tweaks of the old 20-stock search*.

## Why we stop

- 200 research trials are recorded in `reports/trial_registry.jsonl`.
  Zero passed the pre-agreed gate `|cagr_vs_gold| < 0.02` and
  `max_drawdown > -0.10` across all windows and presets.
- The closest arm (`h3_top1`) is close only in the loose `settings` preset;
  under the pre-registered `frozen` preset it is far from gold, and the live
  engine does not run it (`declared h3 / actual momentum`).
- Idea 1 (cross-sectional market state) changed 1 decision out of 96 and
  failed under frozen. Idea 2 (purged walk-forward) is a methodological fix,
  not an alpha source. Idea 3 (partial adjustment) reduced trades by at most
  3 in the whole grid and passed the gate zero times.
- The panel has only OHLCV/value/trade-count columns — no profitability,
  quality or valuation data. Breadth is effectively one bet because every
  arm is top-1. Literature is explicit that price/volume-only, high-turnover
  signals decay fastest and that this N of trials makes a "winner" most likely
  luck.

## What is frozen now

- The research verdict remains: **no system in this repo beats gold;
  recommendation is gold.** See `README.md` and `reports/FINAL_NUMBER.md`.
- The app stays paper-only (`trading_enabled=false`). No live broker
  credentials exist and none should be added for this research line.
- User-authored rules remain `status=research / verdict=UNVALIDATED`;
  `reports/user_scripts/audit.jsonl` keeps the record.
- The running Docker stack (web/ollama/sandbox) stays as a research
  workbench, not a trading system.

## What would reopen the search

Only a *new* pre-registered project with evidence that is not available here:

1. A new point-in-time dataset with fundamental/quality fields and a broader,
   survivorship-free universe; plus
2. a written hypothesis and trial budget BEFORE touching the data; plus
3. the existing purged folds, trial registry and strict accept gate applied
   to the new data.

Re-running more parameter searches on `data/processed/panel_v2.parquet` is
explicitly out of scope.

## Current state for handover

- Full suite: 269 passed.
- Service health: web/ollama/sandbox healthy via `docker compose ps`.
- Latest local commits before this file: `fdfbece`, `5e45fdc`.
- Clone/test instructions: `docs/CLONE_TEST.md`.
- Detailed experiment log: `docs/KAGGLE_EXPERIMENTS.md`.


## 2026-11-24 clarification — expanded live watch universe

Fourteen additional symbols were added to the live watch/decision universe only.
The frozen 20-name research panel, benchmark, trial registry and verdict are
unchanged. Live rule hashes carry `__expanded34_UNVALIDATED` so a paper
decision cannot be mistaken for the frozen research rule.
