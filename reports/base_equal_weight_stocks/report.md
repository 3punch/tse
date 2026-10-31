# Run `base_equal_weight_stocks` — gold-numeraire tear sheet

Sessions: **231** · from 2025-01-01 to 2025-12-31

## Headline (all in gold units)

| Metric | Value |
|---|---|
| Terminal gold wealth | 0.2882 |
| Annualised excess vs gold | -135.72% |
| Information ratio | -2.32 |
| Mean daily relative log return | -0.00539 |
| 90% stationary-bootstrap CI (daily) | [-0.00922, -0.00126] |
| Max relative drawdown | 74.97% |
| Time under water | 98.7% |
| Rolling 120d hit rate | 0.00 |
| Cost drag (cost / final wealth) | 1.81% |
| Mean daily one-way turnover | 1.31% |
| Stock fill ratio | 57.82% |
| Stuck (blocked) order-days | 77 |

## Notes and caveats

- Gold is marked with the daily series; the intraday gold clock is a known
  approximation (BLUEPRINT §8.3), tested by the gold-clock shift sweep.
- Positions are held in adjusted shares and marked with adjusted prices, so
  dividends are credited at the ex-date (slightly optimistic: cash arrives later).
- Entry costs are included: a 100% gold run ends below 1.0 by the purchase fee.
- With one calendar year of data the acceptance thresholds cannot be proven;
  see docs/GATES.md.

## Figures

![equity_gold.png](equity_gold.png)

![rolling_120.png](rolling_120.png)

![drawdown.png](drawdown.png)

![weights.png](weights.png)

![turnover_cost.png](turnover_cost.png)

## Execution summary

- orders: 250, slices: 281
- fees: 11,922,209 rial, slippage: 2,085,592 rial
- fill status: filled=201, halted=52, blocked_lock=28
