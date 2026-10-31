# Run `base_gold` — gold-numeraire tear sheet

Sessions: **231** · from 2025-01-01 to 2025-12-31

## Headline (all in gold units)

| Metric | Value |
|---|---|
| Terminal gold wealth | 0.9988 |
| Annualised excess vs gold | +0.00% |
| Information ratio | 0.00 |
| Mean daily relative log return | +0.00000 |
| 90% stationary-bootstrap CI (daily) | [+0.00000, +0.00000] |
| Max relative drawdown | 0.00% |
| Time under water | 0.0% |
| Rolling 120d hit rate | 1.00 |
| Cost drag (cost / final wealth) | 0.04% |
| Mean daily one-way turnover | 0.43% |
| Stock fill ratio | n/a |
| Stuck (blocked) order-days | 0 |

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

- orders: 1, slices: 1
- fees: 1,160,000 rial, slippage: 0 rial
- fill status: filled=1
