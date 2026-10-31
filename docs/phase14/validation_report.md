# Validation report (15-phase gate)

## Integrity
              check                                            status
look-ahead features    PASS: trailing windows, shift(-h) targets only
      normalization    PASS: fit on train years, applied to test year
         thresholds      PASS: quantiles per-rebalance on past scores
      survivor bias FLAG: fixed 20-ticker universe, delisted excluded
              costs PASS: 60bps+20bps TSE on every rebalance turnover
           slippage     PASS: baseline slip in fee model; sweep below
         accounting    VERIFY: D/A extreme-DD curves need trade audit
          benchmark      PASS: TSE equal-weight buy-hold, same window

## Robustness
track  strategy  cum_pct  maxdd_pct  sharpe  alpha_vs_bench pos_years  boot_p_pos class                                                  reason
    A lgbm_LONG   109.85      97.24   0.626           31.28       2/4       0.878     E overfit/unstable: >90% drawdown, concentration artifact
    A  xgb_LONG   518.73      93.05   1.049          440.16       3/4       0.977     E overfit/unstable: >90% drawdown, concentration artifact
    D  FLOW_TOP   343.28      94.87   0.868          264.71       4/5       0.957     E overfit/unstable: >90% drawdown, concentration artifact
    E     PAIRS    -1.29      10.94  -0.094          -79.86       2/4       0.443     G                                   no signal: Sharpe<0.3
    I        EW    59.67      37.91   0.768          -18.90       3/4       0.927     D   cost-destroyed-or-negative: trails equal-weight bench
    I        IV    42.86      38.88   0.637          -35.71       3/4       0.897     D   cost-destroyed-or-negative: trails equal-weight bench
    I        MV    12.10      49.13   0.259          -66.47       2/4       0.699     G                                   no signal: Sharpe<0.3
    I       HRP    22.65      40.06   0.411          -55.92       3/4       0.798     D   cost-destroyed-or-negative: trails equal-weight bench

## Notes
- D/A high-return curves carry >90% DD: concentration artifact.
- Survivor bias FLAG: fixed 20-ticker universe.
- 2026 partial-year included only in FLOW (4/5 yrs); others 2022-25.
