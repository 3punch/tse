# Phase 12 — Multi-Asset Tactical Allocation Agent
**Status: first code iteration (data fusion + backtesting engine).**

## 1. Why this pivot

Phases 7-11 proved single-stock daily direction is unwinnable under
friction (best honest 4-yr trading result +0.68% vs CPI +290.68%,
AUC ~= 0.5). The brief pivots to *allocation* over *prediction*:
harvest regime-level drifts (TSE bull / inflation shock / stagnation)
across TSE equities, gold ETFs, free-market USD and cash.

## 2. Architecture

DATA FUSION (phase12_data.py): TSE 20 tickers -> TSE_EW + sector
legs + gold close + USD close + cash -> unified daily matrix.
REGIME DETECTION: causal trailing windows -> 5 states
(TSE_BULL, BEAR_STAG, INFLATION_SHOCK, GOLD_BULL, TRANSITION).
OPTIMIZER: regime-conditioned mean-variance, maximise net Sharpe
minus turnover cost and concentration penalty (scipy SLSQP).
Fallback: regime prior + inverse-vol blend.
EXECUTION SIM: per-leg fees, slippage, price-limit lockup queue.
AUDIT: walk-forward 2022-2026 vs 100% GOLD and 100% USD baselines.

No Deep RL in iteration 1: stable_baselines3/gymnasium are NOT
installed here. A DQN on ~1,200 daily bars x 5 assets would be
sample-starved and opaque. Iteration 1 uses a transparent auditable
optimizer behind a Policy interface (get_weights(state) -> weights)
so an RL policy can replace it later. Torch MLP regime scorer hook
included (torch 2.14 IS installed).

## 3. Data: real vs synthetic

- TSE 20 tickers OHLCV from .cache/phase8/dataset_1d.parquet
  (2021-05..2026-09): REAL.
- TSE_EW + sector composites built from the 20 tickers:
  REAL-derived proxy (NOT TEDPIX).
- Gold ETF daily close via --gold-csv date,close, else fetch stub:
  SYNTHETIC fallback, flagged.
- USD/IRR daily close via --usd-csv date,close, else fetch stub:
  SYNTHETIC fallback, flagged.
- Cash: 0% real-terms approx, explicit assumption.

TGJU publishes no history endpoint; brsapi/wallstreet/nerkh time
out (re-verified Phases 8/10/11). phase12_data.py ships fetch stubs
that try, fail loudly, and fall back to a clearly-labelled
CPI-anchored random-walk proxy so the engine runs end-to-end WITHOUT
presenting synthetic legs as measured data. Outputs carry
gold_is_synthetic / usd_is_synthetic flags plus warning banner.

## 4. Trading space

Assets: TSE_EW (or 4 sector legs in --universe sector), GOLD, USD,
CASH. Weights long-only, sum to 1, 0-100% each with optional caps
(--cap-tse, --cap-gold, --cap-usd). Fractional. Rebalance on
--rebalance cadence (default 20 sessions ~= monthly); between
rebalances the book drifts with prices (no daily trading).

## 5. Frictions (always on)

- TSE equity: 0.60%/side (1.2% round-trip), 20 bps slippage.
- Gold ETF: 0.075%/side (0.15% rt), 5 bps slippage.
- USD: 0.20% spread-like per turnover unit, 10 bps slippage.
- Cash: zero cost.
- Lockup (damaneh navasan): TSE halts beyond +-7%. When
  |index_ret| >= 6.5% the session is flagged locked: only 50% of
  intended equity-leg turnover executes that day (rest carried to
  next session) plus 150 bps adverse slippage on executed part.
  Symbol-level queues unobservable from index data, so this
  index-level proxy is conservative and explicit.

## 6. Regimes (causal, 6 inputs -> 5 states)

Features on trailing windows only: tse_mom20, tse_mom60, tse_vol20,
breadth (share of tickers above SMA20), gold_vs_tse_60 spread,
usd_mom60. Rule cascade with hysteresis (--regime-hold sessions
minimum dwell): INFLATION_SHOCK (USD surging + TSE weak real) ->
overweight GOLD/USD; TSE_BULL -> overweight TSE; BEAR_STAG ->
CASH/GOLD; GOLD_BULL -> GOLD; else TRANSITION (balanced inv-vol).

## 7. Optimizer

Per rebalance: shrinkage-estimated mu/Sigma on --lookback sessions,
regime tilt added to mu (--tilt scale), then SLSQP maximises
Sharpe_net = (w.mu - cost(w,w_prev)) / sqrt(w.Sw) minus
concentration penalty, subject to caps + sum-to-one. cost() uses
the real fee+slippage table. Solver failure -> audited fallback
(regime prior blended with inverse-vol). Fully walk-forward
(trailing data only).

## 8. Litmus test

Walk-forward 2022-2026 (monthly rebalances, trailing lookbacks).
Baselines: 100% GOLD buy&hold, 100% USD buy&hold (same frictions,
one entry ticket + drift). Table per year + aggregate: cumulative
return, Sharpe, MaxDD, monthly win rate, total fees. Plus vs-CPI
line (World Bank FP.CPI.TOTL.ZG).


## 11. First backtest result (2022-2025, plumbing validation)

Broad universe (TSE_EW/GOLD/USD/CASH), monthly rebalance, lookback
120, tilt 0.5, run 2026-10-05:

| Strategy | Cum. | Ann. | MaxDD | Sharpe | Win% | Fees |
|---|---|---|---|---|---|---|
| TACTICAL | +87.9% | +18.3% | -17.0% | 1.50 | 72.3 | 3.05 |
| GOLD_BH (synthetic!) | +90.7% | +18.8% | -25.5% | 1.10 | 63.8 | 0.00 |
| USD_BH (synthetic!) | +285.7% | +43.4% | -13.3% | 2.13 | 70.2 | 0.00 |

Sector universe (cap-tse 0.6): TACTICAL +81.5%, MaxDD -24.5%.
Regime mix: TRANSITION 37%, GOLD_BULL 36%, BEAR_STAG 17%,
TSE_BULL 10%. Lockups hit: 26 sessions queued at 50% fill +150bps.

READ THIS CORRECTLY: gold/usd legs are CPI-anchored random walks
(seeds 7/11), so USD_BH "beating" everything proves NOTHING about
alpha - it proves the plumbing works (regimes detect, optimizer
solves via SLSQP every rebalance, lockup queue carries, fees
accrue, baselines drift). The tactical book kept vol lower than
either synthetic baseline while staying invested. The engine is
ready for REAL gold/usd CSVs via --gold-csv/--usd-csv; until then
no allocation claim is valid. Vs CPI (43.5/44.6/32.5/42.2%) the
tactical book beats inflation 0/4 years - same honesty rule as
Phase 11.

## 9. Files and reproduction

- src/models/phase12_data.py: fusion, TSE legs + gold/usd/cash.
- src/models/phase12_multiasset.py: regimes + optimizer + sim + CLI.
- .cache/phase12/: matrix.parquet, weights.csv, equity.csv,
  metrics.json, report table.

powershell:
  python src/models/phase12_multiasset.py --rebalance 20 --lookback 120
  python src/models/phase12_multiasset.py --gold-csv path/to/gold.csv
    --usd-csv path/to/usd.csv
  python src/models/phase12_multiasset.py --universe sector --cap-tse 0.6

## 10. Limitations and next steps

1. Until real gold/USD CSVs are supplied, NO return claim vs
   baselines is valid - fallback legs are CPI-anchored random
   walks, good for plumbing not alpha claims. 2. TSE_EW is 20
   large-caps, not TEDPIX. 3. Next: plug real CSVs, torch DQN
   policy behind Policy interface, symbol-level queue data if ever
   available.


