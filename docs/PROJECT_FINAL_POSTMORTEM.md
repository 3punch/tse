# PROJECT FINAL POSTMORTEM — Phases 1–13

## 0. One-paragraph verdict

No model beat buy-and-hold after frictions. Not once, on any
market, in any phase. TSE XGBoost/LightGBM: AUC ~0.5, net
+0.68% over 4 years vs CPI +290.68%. Real-data tactical:
+328.8% vs real gold +1813.8% and real USD +677.4%. Global
PPO: -67.83% vs BTC +83.66% and gold +141.16%. The honest
MV baseline (+50.9%) beat PPO on every axis. Triple
convergence on three markets, five model families, real and
synthetic data: the conclusion is the signal-to-noise ratio,
not the code.

## 1. Phase-by-phase evidence ledger

| Ph | Market / model | Net result | Benchmark | Litmus |
| 7 | TSE XGB swing, ATR exits | many configs flat/neg | — | plumbing |
| 8 | TSE LGBM/XGB 1d | AUC~0.5 | — | fail |
| 9 | + risk overlay | DD -25%->-8.9%, ret still ~0 | — | fail |
| 10 | walk-forward + regime filter | 2025-only signal | — | fail |
| 11A | swing pivot, pure cash | +0.68% 4yr | CPI +290.68% | 0/4 yrs |
| 11B | + assumed gold yield | +147.5% (58.4% assumed) | CPI | 0/4 real |
| 11C | sector-regime variant | -13.35% | CPI | 0/4 |
| 12syn | MV tactical (synth legs) | +87.9% | synth USD +285% | invalid* |
| 12real | MV tactical (REAL عیار+USD) | +328.8% | gold +1813.8%, USD +677.4% | FAIL |
| 13MV | MV long/short global | +50.86%, sh 0.74 | BTC +83.7%, gold +141.2% | fail |
| 13PPO | PPO walk-forward OOS | -67.83%, sh -0.06 | BTC +83.7%, gold +141.2% | FAIL |

*12syn baselines were CPI-anchored random walks: proved
plumbing only, zero alpha content. Flagged at the time.

## 2. Root-cause decomposition

### 2.1 No predictive signal (primary cause, ~70% of failure)

- TSE direction: test AUC 0.491/0.539/0.495 (2022-24),
  0.611 in 2025 only. Mean ex-2025 ~= 0.51: coin flip.
- Phase 11 swing labels: base rate 12.15%, median MFE
  +4.39% vs MAE -4.11%: expansions exist, predictors don't.
- Sentiment ablation (Ph13): corr(sent,w) in [-0.14,+0.12]
  on all 5 legs: policy ignores the sentiment index.
- 2025 recurs as the sole green year in Ph10, Ph11, Ph13MV:
  year-specific, not model-specific. Disqualify single-year
  headlines until a second independent year confirms.

### 2.2 Frictions (secondary cause, ~25%)

- TSE 1.2% round-trip vs median MFE 4.39%: cost floor eats
  the majority of winnable moves. Ph11: frictionless +12.49%
  -> net +0.68%: ~95% of gross edge consumed.
- Lockups: 26 sessions (Ph12syn) / 34 (Ph12real) at 50% fill
  +150bps adverse slip. Queue proxy is index-level and
  conservative; symbol-level queues would cost MORE.
- Global 5bps: PPO turnover 823.1 -> 0.412 equity drag.
  Real but <1/3 of PPO's gap: negative gross edge dominates.
- Lesson: any daily TSE rotation must clear >1.5%/trade
  gross expectancy. Ours never did.

### 2.3 Overfitting vs regimes (~5%, amplifier not cause)

- 2021-bull longs into 2022 crash (PPO -77% vs BTC -65%).
- 2023 bull: PPO +109% still trails BTC +154%.
- 2024-25 breakouts: PPO negative while gold +27/+63.
- Regularisation (shrinkage, tilt, dd-penalty, seed 0,
  deterministic rollouts) narrowed variance but could not
  create edge. Regime labels describe the past; they don't
  predict the next leg's winner.


## 3. Code and architecture self-audit

### Bugs found and FIXED (6 in Ph11, 1 in Ph13)

5.1 absolute reversal threshold liquidated winners next bar:
hold 3.69->8.86 sess, Sharpe 0.35->1.47. 5.2 absolute cut-off
selected 97.6% of bars -> quantile cut-offs. 5.3 unbounded
target_rr (RMSE 7.1) -> clip [-5,+10]. 5.4 entry slippage
bypassed (raw open) -> entry_fill hook. 5.5 accuracy-at-0.5
showed 78% for a useless model -> AUC + precision. 5.6
defensive rotation never triggered -> idle-cash rule.
Ph13: random rollout start covered ~9mo/yr -> deterministic
start=window, full 11-12mo/yr, all numbers re-run.

### Leakage status: CLEAN

Trailing windows only; train [Y-2,Y-1] -> test Y; quantile
cut-offs fit on validation; deterministic seeds; fees and
lockups always on; synthetic legs flagged + bannered, never
presented as alpha (12syn explicitly marked invalid).
Remaining index-vs-symbol lockup proxy is conservative
(real queues cost more), so the bias flatters us, not BH.

### Verdict on cause

Code-limited? No: six fixes raised Sharpe 4x and the
verdict did NOT change. Efficient-market? Yes in the
operational sense: at these bars/features/costs the
signal-to-noise ratio is ~0. The machinery (SLSQP solves,
env accounts, WF stitches) is proven; the predictors are
not. Conclusion is mathematical, not implementational.

## 4. Final recommendation: DO NOT DEPLOY

- No AI/ML variant generated systematic net alpha vs
  buy-and-hold on any market after full frictions.
- Diversified risk-managed books structurally trail
  concentrated winners in this window (gold +1813.8% real
  domestic; +141.2% global). Sharpe-maximisation
  under-weights historic bull legs by construction.
- The ONLY mandate-grade numbers in 13 phases are passive:
  real gold and real USD/BTC buy-and-hold.
- Live capital: do not fund TSE active rotation, MV
  tactical, or PPO. If exposure is wanted, hold the passive
  hedge directly and pay 2 tickets of fees, not 500.
- Reopen active work ONLY on: new measured data (order-book
  depth, real FX/gold flow, sector flows), longer bars, or a
  non-predictive (relative-value/event) edge — with the
  Phase 10 min-trades guard, Phase 11 quantile cut-offs +
  AUC diagnostics, and always-on friction model retained.
