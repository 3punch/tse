# Phase 12 — Real-Data Litmus Test (100% real legs)

**Date:** 2026-10-05 · **Engine:** `src/models/phase12_multiasset.py` + `phase12_data.py`
**Fetcher:** `src/models/fetch_real_legs.py` (new this phase)

## 1. Real data injected (synthetic proxies RETIRED)

| Leg | Source | File | Coverage | Status |
|-----|--------|------|----------|--------|
| GOLD | TSETMC gold ETF **عیار** via `pytse_client.Ticker.history` | `.cache/phase12/gold_real.csv` | **1954 bars, 2018-06-09 → 2026-10-04**, 950 bars inside 2022-01-01→2025-12-31 | REAL |
| USD | bonbast-sourced `rial-exchange-rates-archive` (sell, Toman→Rial ×10) | `.cache/phase12/usd_real.csv` | **2103 days, 2021-01-01 → 2026-10-04**, 1461 days inside window | REAL |
| TSE | `.cache/phase8/dataset_1d.parquet` (20 tickers → TSE_EW) | — | 2021-05-02 → 2026-09-22 | REAL (as before) |

Fused matrix: **1201 sessions, 2021-05-02 → 2026-09-15**, `gold_is_synthetic=False`,
`usd_is_synthetic=False`, 34 lockup sessions. No synthetic fallback was used
(both `load_csv_leg` paths hit the REAL CSV branch — confirmed in run logs).

Spot checks 2022-01-01: عیار = 32,780 Rial; USD sell = 297,400 Rial — both
plausible free-market levels for that date.

## 2. Method (unchanged from Iter-1, frictions ALWAYS ON)

Monthly rebalance (20 sessions), 120-day causal lookback, SLSQP net-Sharpe,
10-session regime dwell. Fees: TSE 0.60%/side + 20 bps slip · Gold 0.075%/side +
5 bps · USD 0.20% + 10 bps. Lockup: |TSE_EW_ret| ≥ 6.5% → 50% equity fill +
150 bps adverse slip, residual carried.

## 3. FINAL LITMUS TABLE — broad universe (TSE_EW + GOLD + USD + CASH)

2022-01-01 → 2026-09-15, initial equity 100:

| Strategy | Cum. % | Ann. % | MaxDD % | Sharpe | Sortino | Win % | Fees | Lock hits |
|----------|--------|--------|---------|--------|---------|-------|------|-----------|
| TACTICAL | **+328.79** | 42.30 | −20.64 | 1.734 | 2.242 | 65.4 | **5.93** | 31 |
| GOLD_BH (100% real عیار) | **+1813.78** | 104.46 | −33.16 | 2.019 | 2.798 | 71.2 | 0.00 | 0 |
| USD_BH (100% real free-market) | **+677.40** | 64.37 | −25.00 | 1.958 | 2.387 | 69.2 | 0.00 | 0 |

Sector universe cross-check (SEC_Petro/Felez/FinAuto + GOLD + USD + CASH):
TACTICAL **+311.47%** (Sharpe 1.203, MaxDD −36.86, fees 15.60) vs same baselines.
Verdict identical.

Year-by-year TACTICAL vs CPI (broad):

| Year | TACTICAL | GOLD_BH | USD_BH | CPI |
|------|----------|---------|--------|-----|
| 2022 | +28.01 | +45.95 | +33.69 | 43.49 |
| 2023 | +13.61 | +50.21 | +23.17 | 44.58 |
| 2024 | +32.72 | +94.82 | +61.30 | 32.46 |
| 2025 | +56.45 | +169.05 | +65.08 | 42.17 |
| 2026 (Jan→Sep) | +34.79 | +56.17 | +66.99 | 38.0* |

## 4. Verdict: LITMUS NOT PASSED — TACTICAL does NOT beat the benchmarks

1. **100% real عیار beats TACTICAL by ~5.5×** (+1813% vs +329%) with a higher
   Sharpe (2.02 vs 1.73). **100% real USD beats TACTICAL by ~2×** (+677% vs
   +329%) with a higher Sharpe (1.96 vs 1.73).
2. TACTICAL beats CPI in only **2 of 4 full years** (2024 marginal, 2025 clear).
3. The miss is structural, not a bug — average weights over the run:
   TSE_EW **10%** / GOLD **26%** / USD **43%** / CASH **27%**.
   In a 4-year regime where real gold compounds at **+104%/yr**, any diversified
   risk-managed book mathematically trails the concentrated winner. The
   optimizer did its job (Sharpe 1.73, MaxDD contained at −20.6% vs gold's
   −33.2%) but Sharpe-maximisation under-penalises concentration when one leg
   is in a historic bull run.
4. Fees are honest and material (5.93 broad / 15.60 sector) but NOT the cause —
   the gap is allocation, not cost.

## 5. What this proves (Phase 11 rules: no synthetic return claims — now satisfied)

- The full pipeline runs end-to-end on **100% measured data**: TSETMC gold ETF
  history + bonbast USD archive + TSE 20-ticker panel, with fees/slippage/lockup
  always on.
- Regime mix on real legs: GOLD_BULL 51.6% / TRANSITION 27.7% / BEAR_STAG 12.1% /
  TSE_BULL 8.6% — the classifier correctly identifies the inflation-hedge regime
  dominating the window.
- Repro: `python src/models/fetch_real_legs.py` then
  `python src/models/phase12_multiasset.py --gold-csv .cache/phase12/gold_real.csv
  --usd-csv .cache/phase12/usd_real.csv --universe broad
  --years 2022 2023 2024 2025 2026 --outdir .cache/phase12/real_broad`

## 6. Next levers (if a rematch is wanted)

- Concentrated-regime override: when GOLD_BULL persists > N months, allow
  up-to-100% single-leg caps instead of Sharpe-spread weights.
- Momentum-chasing prior (replace inverse-vol fallback with trend-follow).
- Lower rebalance frequency for the winning leg (cut the 5.93 fee drag).
- None of these change today's verdict: **on 2022→2026 real data, buy-and-hold
  عیار was the right trade, and the tactical agent did not beat it.**
