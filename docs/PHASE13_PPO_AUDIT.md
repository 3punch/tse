# Phase 13 — PPO Walk-Forward Audit (walk-forward, frictions ON)

Method: per test year Y, PPO(60k steps, seed 0) trained on
[Y-2, Y-1] (+2021 for 2022), tested ONLY on Y. Full-year OOS
rollouts (deterministic, start=window). Fee 5bps/turnover unit.
Legs: BTC/ETH/SOL (Binance spot 1d) + EURUSD/XAUUSD (Yahoo 1d).

## 1. Headline (2022-2025 stitched OOS, net of fees)

| Strategy | Cum% | Ann% | MaxDD% | Sharpe | Sortino |
| Win% | Fees | Trades |
| PPO_WF | -67.83 | -26.63 | 82.89 | -0.064 |
| -0.081 | 44.7 | 0.412 | 517 |
| BTC_BH | +83.66 | +16.40 | 66.93 | +0.552 |
| +0.784 | 56.2 | 0.001 | 2 |
| GOLD_BH | +141.16 | +24.60 | 20.18 | +1.412 |
| +1.644 | 62.5 | 0.001 | 2 |

## 2. Year-by-year OOS (consistency check)

| Year | PPO_OOS | BTC_BH | GOLD_BH |
| 2022 | -77.35 (dd 79.5, sh -0.86) | -65.34 | +2.56 |
| 2023 | +109.31 (dd 16.9, sh +1.96) | +154.46 | +12.31 |
| 2024 | -21.03 (dd 54.8, sh -0.22) | +111.81 | +27.38 |
| 2025 | -14.10 (dd 53.4, sh -0.03) | -7.34 | +62.65 |

PPO positive in 1/4 years. No consistency.

## 3. Behavior

Long 50.8 / Short 42.1 / Flat 7.1 (% of leg-days).
~517 round-trip exposure flips; avg hold 17.9d, median 10d.
Turnover 823.1 units -> fees 0.412 (41.2% of equity drag,
gross of compounding). Avg gross leverage 1.88 of 2.0 cap:
agent runs near-max leverage almost always.

## 4. Sentiment/macro impact

Corr(sentiment, weight): BTC -0.14, ETH -0.14, SOL -0.06,
EUR +0.12, XAU +0.08. Near-zero: the policy ignores the
sentiment index. Crypto sizing anti-correlates weakly
(likely contrarian noise, not signal use).

## 5. Sanity / overfitting

- 2022: both PPO and BTC crash; PPO worse (-77 vs -65)
  -> learned 2021-bull longs, no short adaptation.
- 2023: PPO's only green year still trails BTC by 45pp.
- 2024-2025: PPO negative while BTC +112/-7 and gold
  +27/+63 -> regime transfer fails.
- Fees (0.41) explain <1/3 of the gap; the rest is
  negative gross edge at max leverage.

## VERDICT: LITMUS NOT PASSED

PPO does not beat BTC or Gold after fees, is inconsistent
across OOS years, ignores sentiment features, and trades
~500x more than buy-hold for negative edge. The MV
baseline (+50.9% cum, Sharpe 0.74, fees 0.10) dominates it
on every axis. Do NOT promote PPO. Next: constrain
leverage/turnover, add long-only + gold-tilt priors, or
keep the auditable MV regime policy.
