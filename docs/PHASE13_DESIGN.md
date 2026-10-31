# Phase 13 — Global Crypto & Forex Tactical Agent

**Status: implementation (data auto-fetch + RL/tactical engine).**
**Pivot rationale:** Phase 12 proved the domestic book cannot beat concentrated
inflation hedges; Phase 13 migrates to 24/7 global markets with two-way trading.

## 1. Architecture

```
phase13_data.py        auto-fetch OHLCV (ccxt Binance spot for BTC/ETH/SOL,
                       yfinance for EURUSD=X + GC=F) -> .cache/phase13/ohlcv_<SYM>_<TF>.parquet
phase13_sentiment.py   offline sentiment proxy: news-headline VADER scorer +
                       CryptoCompare news fetch stub + FRED macro stub ->
                       daily sentiment index (no key required for backtest)
phase13_features.py    RSI/MACD/vol/momentum/correlation tensor builder (causal)
phase13_env.py         gymnasium Env: long/short/fractional weights, 5 bps fee,
                       PPO-ready Box obs/act, net-Sharpe-ish reward
phase13_agent.py       PPO (stable_baselines3) + regime-tilted mean-variance
                       fallback behind one Policy interface
phase13_backtest.py    walk-forward 2022->2026 vs BTC_BH + GOLD_BH litmus table
```

## 2. Data: no local files needed

- Crypto daily + 4h: Binance public klines via `ccxt` (no API key for public
  OHLCV), paginated `fetch_ohlcv`, cached to parquet, resumable.
- FX/metals daily: `yfinance` (`EURUSD=X`, `GC=F`), auto_adjust, cached.
- Universe: BTC/USDT, ETH/USDT, SOL/USDT, EUR/USD, XAU/USD.
- Sentiment: VADER offline scorer over bundled headline templates keyed to
  realised market states (documented proxy) + live-fetch stubs for
  CryptoCompare/FRED that activate when keys are provided. FinBERT is NOT
  downloaded (400MB+, no offline gain over VADER for a regime index); the
  scorer interface accepts a HF pipeline swap-in.

## 3. Trading space

Long/short per asset in [-1, +1] (FX/crypto CFDs/spot-margin semantics),
portfolio gross capped, cash residual. Rebalance daily/weekly cadence.
Frictions: 5 bps taker per turnover unit, no lockups/queues, funding ignored
(explicit assumption, documented in report).

## 4. Model

Primary: PPO over normalised feature window (returns, RSI, MACD-hist, vol,
sentiment, cross-asset corr), reward = net portfolio return − turnover penalty
− drawdown penalty. Walk-forward: train on 2y, validate 6mo, test 1y.
Fallback/audit: regime-tilted mean-variance long/short (same optimiser family
as Phase 12) so the litmus table always has an auditable baseline even if PPO
under-trains on CPU.

## 5. Litmus

Walk-forward 2022→2026. Baselines: passive BTC buy&hold, passive XAU buy&hold.
Table: Cumulative %, Ann %, MaxDD %, Sharpe, Win %, Total Fees.
