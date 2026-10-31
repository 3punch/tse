# The wrapper spread — the first structure that beats gold net

**Status: candidate, not a solution.** It clears gold at a 0.5–1.0% coin spread and  
dies above ~1.3%. The spread is unmeasured. Everything below is one number away  
from being either a deployable strategy or another dead end.

---

## 1. The idea, and why every previous attempt failed

Every earlier attempt fought gold's +63%/yr drift with a stock book. That is a  
structural loss: the stock universe lost 0.438% per 3 sessions to gold, so the book  
starts ~35 points behind every year and has to out-select its way back.

This attempt never leaves gold. It holds gold through **one of two wrappers** — the  
Emami coin, or 18k bullion via a fund — and switches to whichever is cheap relative  
to the other.

```
premium_coin_t = coin_price_t / (melt_per_coin_t) - 1
premium_18k_t  = 18k_price_t  / (melt_per_gram_t) - 1
spread_t       = premium_coin_t - premium_18k_t

return of holding the coin instead of bullion over [t, t+1]
    = log(coin_{t+1}/coin_t) - log(18k_{t+1}/18k_t)
```

Both legs are gold, so the numeraire cancels. You keep gold's drift and only trade  
the relative mispricing. **The benchmark is no longer a 63% headwind.**

## 2. The premium series

|                         | mean        | std       | p5    | p95   | AR(1)     |
| ----------------------- | ----------- | --------- | ----- | ----- | --------- |
| Coin premium vs melt    | +14.58%     | 9.85%     | —     | —     | —         |
| 18k premium vs melt     | +0.88%      | 2.61%     | −3.2% | +4.4% | 0.696     |
| **Spread (coin − 18k)** | **+13.69%** | **8.51%** | —     | —     | **0.985** |

That AR(1) of 0.985 is the whole story. **The spread is a trend, not a  
mean-reverting spread.** A value rule ("buy the cheap wrapper") never fires: on an  
expanding z-score the share of days with z < −1 is **0.0%** in the dev period. The  
coin is structurally more expensive than bullion and the gap drifted from +29%  
(2023) to +1% (2026) without ever becoming cheap.

## 3. What works: momentum, not value

Hold the coin while its premium is *rising* relative to bullion; hold the fund  
otherwise. Signal: `spread_t − spread_{t−20}`, no threshold, no look-ahead.

| window | coin round trip | dev 2021-24 | 2025 OOS   | switches (dev) |
| ------ | --------------- | ----------- | ---------- | -------------- |
| 20d    | 0.50%           | **+16.8%**  | **+13.9%** | 100            |
| 20d    | 1.00%           | **+5.4%**   | **+2.9%**  | 100            |
| 20d    | 1.25%           | +0.1%       | −2.2%      | 100            |
| 20d    | 1.50%           | −4.9%       | −7.1%      | 100            |
| 20d    | 2.00%           | −14.3%      | −16.1%     | 100            |
| 40d    | 0.50%           | +15.1%      | −4.2%      | 82             |
| 40d    | 1.00%           | +5.8%       | −10.0%     | 82             |
| 60d    | 0.50%           | +13.2%      | +1.4%      | 52             |
| 60d    | 1.00%           | +7.2%       | −3.2%      | 52             |

All figures are **CAGR vs holding the gold fund** — i.e. excess over gold, net of  
switching costs, in gold units. A positive number means the strategy beat gold.

**At a 0.5% coin spread this is not close: +13 to +17%/yr in dev, +1 to +14% in  
2025.** At 1.0% it is +5–7% in dev but only survives out of sample at the 20-day  
window. Above 1.25% it is negative everywhere.

## 4. Break-even

At the 20-day window, 100 switches over 3.2 dev years (31/yr), each costing  
`0.5 × (coin_rt + 2 × fund_leg)`:

```
gross available per switch ≈ 0.77%
0.5 × (c + 0.0024) = 0.0077  ->  c ≈ 1.30%
```

**Break-even coin round-trip spread ≈ 1.3%.** Below it the wrapper switch beats  
gold; above it, gold wins.

This is the *same threshold* meta-labeling produced in the playbook (1.4%), arrived  
at by an entirely different route. Two independent methods landing on ~1.3% is the  
most useful convergence in the whole project: it says the entire question reduces to  
one measurable number.

## 5. Why this is not yet a solution

Four honest problems, in order of severity:

1. **The spread is unmeasured.** The result is a function of a number nobody has.  
   At 0.5% it is a strong strategy; at 2% it is a reliable loser.
2. **Window instability out of sample.** The 20-day window gives 2025 +2.9%; the  
   40-day gives −10.0%. Choosing 20 *after* seeing 2025 would be exactly the  
   selection bias that produced the fake 4% alpha. **A pre-registered rule would  
   have to pick the window before 2025, and the honest default (20d) is the one  
   that happens to work — which is a reason for suspicion, not confidence.**
3. **100 switches is a lot.** 31 round trips a year on the coin leg. Any  
   underestimation of the spread, any slippage on a physical coin, any day the  
   dealer does not answer, and the edge is gone.
4. **The premium is compressing.** +29% in 2023, +1% in 2026. The 2026 slice is  
   −0.1%: with the premium near zero there is nothing left to switch on. A strategy  
   fitted to 2021-2024 would find no trades today.

## 6. The decision rule this gives you

| If the coin round-trip spread is | Then                                                                 |
| -------------------------------- | -------------------------------------------------------------------- |
| **≤ 0.5%**                       | deploy the wrapper switch; +13–17%/yr over gold in dev, +14% in 2025 |
| **0.5 – 1.3%**                   | marginal; needs meta-labeling to cut switches from 31/yr to ~10      |
| **> 1.3%**                       | dead — hold the fund and stop                                        |

Nothing else in this project has a decision rule this sharp. Every other line  
failed on the merits; this one fails or succeeds on a measurement.

## 7. How to measure the spread in two weeks

1. Call three Tehran coin dealers daily, ask for the Emami buy and sell price.  
   Record `date, dealer, bid, ask` — three rows a day, 14 days.
2. Compute the median relative spread `(ask − bid)/mid`. If it is ≤0.5% for two of  
   three dealers, the strategy is live at the top of the table.
3. Also ask for the **Bahar** quote: the same trade exists there with a thinner  
   premium, and a second instrument doubles the signal frequency.
4. If the answer is "we quote 1.5%", stop the coin line permanently and hold gold.

Cost of the measurement: fourteen phone calls. Value: it decides the project.

## 8. What I would do next, in order

1. **Make the fourteen calls.** Nothing else matters until this number exists.
2. If the spread is ≤0.5%: pre-register the 20-day momentum rule, add hysteresis  
   (switch only when the 20-day change exceeds 1%), and re-test on 2025–2026.
3. If it is 0.5–1.3%: put the meta-labeler from the playbook in front of the switch  
   to cut the 31 round trips to ~10, which moves break-even to ~2.5%.
4. Never run this with a stock leg attached. The whole point is that the numeraire  
   cancels; adding stocks reintroduces the drag that killed every previous attempt.

## 9. Bottom line

The structure that beats gold is **staying in gold and arbitraging the wrapper**,  
not picking better stocks. Gross, it is worth ~24%/yr at a 1% spread and ~44%/yr at  
0.5% — comfortably above gold's 63% only when the spread is small, which is exactly  
the open question.

At a 1% spread and the honest 20-day window it makes **+5.4%/yr over gold in dev and  
+2.9% in 2025**. That is the first positive net-of-gold, net-of-cost number this  
project has produced. It is also fragile in the specific way that all real edges  
are fragile: it depends on a cost you have not yet measured, on a premium that is  
currently near zero, and on a parameter whose neighbours do worse.

Measure the spread. Then this becomes either a strategy or a closed file, and  
either outcome is better than another month of model tuning.

---

## Files

| what          | path                                      |
| ------------- | ----------------------------------------- |
| Results table | `fund_premium/wrapper_spread_results.csv` |
| Script        | `scripts/wrapper_spread.py`               |
