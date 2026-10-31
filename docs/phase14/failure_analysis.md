# Failure analysis

## G: no signal
PAIRS -1.29% (Sharpe -0.09); MV +12% trails bench by 66pp.

## D: cost-destroyed-or-trails-bench
EW +59.7%/IV +42.9%/HRP +22.7%: positive but trail TSE-EW bench +78.6% — construction adds no edge.

## E: overfit/unstable
A_lgbm/A_xgb/D_FLOW: DD 93-97%, SINGLE_YEAR_DEPENDENCE (2025 carries), lockup-ride concentration.

## B/C proxies
Events: lock +0.4% CAR (n=9), vol-shock +2.1% (n=54, hit 59%). Alt: all |corr|<=0.07, sentiment decay flat. Micro proxies |corr|<=0.095. Meta-label AUC 0.40-0.50, filtering DESTROYS baseline (2023 +0.58->-0.22).
