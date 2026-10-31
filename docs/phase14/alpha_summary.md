# alpha_summary — Phase 14 battery (net of costs)

| Track | Experiment | Net cum% | Sharpe | MaxDD% | Class |
| A-xgb | ranker long top4 | +518.73 | 1.049 | 93.05 | E |
| D | flow top4 | +343.28 | 0.868 | 94.87 | E |
| A-lgbm | ranker long top4 | +109.85 | 0.626 | 97.24 | E |
| I-EW | equal weight | +59.67 | 0.768 | 37.91 | D |
| I-IV/RP | inv-vol / risk parity | +42.86 | 0.637 | 38.88 | D |
| I-HRP | hierarchical RP | +22.65 | 0.411 | 40.06 | D |
| I-MV | mean-variance | +12.10 | 0.259 | 49.13 | G |
| E | pairs (<=8, z=2/0.5) | -1.29 | -0.094 | 10.94 | G |
| G | momentum buckets | neg net all | neg | ~99 | D |
| H | meta-label filter | destroys base | AUC<=0.5 | — | G |
| B | pseudo-events | CAR +0.4/+2.1% | — | — | C |
| C | alt-data corr | |r|<=0.07 | — | — | G |
| F | micro proxies | |r|<=0.095 | — | — | B* |

B* = needs NEW data (no book exists). Highest next-data EV.

Highest net alpha: A-xgb +519%. Survived costs: D_FLOW to
~100-200bps — but fails stability. Failed: E/H/C/G-quant;
I relatively (trails bench). Missing: L2 book, tick flow,
corp-action calendar, symbol-linked news. Next: collect
book+tape; NO new OHLCV models. Deploy: REJECTED.
NO DEPLOYABLE ALPHA FOUND IN CURRENT DATA.
