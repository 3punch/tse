# Is the IME fund data valid? Is the result reliable?

Two separate questions. Short answer: **the data is dirty but the signal survives the  
dirt; the result is not yet reliable, because the P\&L rests on 15 trades.**

---

## 1. Data validity — five problems, all real

| check            | result                                                          | verdict                                                                                           |
| ---------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| rows per fund    | 24 funds have exactly **149** rows, all starting the same day   | **TGJU truncates at ~150**, not the funds' launch date. We cannot see anything before 2026-02-22. |
| OHLC consistency | **72 rows** where close is outside [low, high]                  | 1.2% of rows are internally impossible                                                            |
| daily jumps      | **62 days with |return| > 20%**, max **+79.1%**, min **−45.5%** | impossible for a gold fund                                                                        |
| jumps by fund    | **every single fund** has at least one |return| > 10%           | systematic, not one broken series                                                                 |
|                  |                                                                 |                                                                                                   |
| gaps             | median 1 day, p95 3 days, **max 87 days**                       | some series have long holes                                                                       |
| stale days       | **29.3%** in the live cross-section                             | nearly a third of days do not print                                                               |

A gold fund cannot rise 79% in a day. Either TGJU's series carries restatements,  
unit changes, or errors — or these funds had genuine corporate events. **I cannot  
tell which without the exchange's own data**, and IME's site was not reachable.

**Provenance caveat:** this is TGJU, a price aggregator, not the Iran Mercantile  
Exchange. For gold and coin prices TGJU validated well against our own  
computation (corr 0.976 against their published bubble). For fund prices there is  
no independent series to check against.

## 2. Does the signal depend on the dirt? No.

Recomputed after progressively cleaning:

| sample                                 | funds | obs   | IC     | gross/signal | × cost |
| -------------------------------------- | ----- | ----- | ------ | ------------ | ------ |
| A. baseline (lotus out)                | 30    | 3,008 | −0.385 | +3.53%       | 15.3×  |
| B. + drop OHLC violations              | 30    | 2,871 | −0.389 | +3.58%       | 15.6×  |
| C. only funds with **no** jump >10%    | **1** | 92    | n/a    | +2.82%       | 12.3×  |
| D. drop jump days **and the next day** | 30    | 2,688 | −0.378 | +2.70%       | 11.7×  |

**The IC is unchanged by every cleaning step** (−0.385 → −0.378). The gross falls  
from 3.53% to 2.70% when jump days are removed — so about **0.8 pp of the 3.5% was  
jump-related**, and 2.7% survives.

Row C is the interesting one: **only one fund in the entire universe has no daily  
move above 10%.** That means the jumps are systemic to the data source, not  
confined to a few bad funds.

## 3. So is the result reliable?

Split the claim in two:

| claim                                      | status                                                                                                  |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------- |
| "the fund premium mean-reverts" (IC −0.38) | **probably true** — n≈2,700–3,000, survives all cleaning, 29–30 independent funds, same sign throughout |
| "you can make 15–18× cost"                 | **not reliable** — that ratio comes from 15 realised trades and an unmeasured spread                    |
| "the strategy is deployable"               | **no** — 6 months, truncated history, 29% stale, no NAV, no bid/ask                                     |

**The IC is a measurement. The P\&L is an anecdote.** Those are different things and  
the project has been careful to keep them apart since M6 — the same distinction  
that killed the stock line's +10.9% and the wrapper's +5.1%/yr.

## 4. What would make the data trustworthy

1. **The exchange's own file.** IME publishes daily fund trades; TGJU is a mirror.     
   One authoritative source would settle the 79% jumps and the truncation.
2. **A NAV series per fund.** Without it, "premium" means "price ÷ 18k gold", which     
   mixes the fund's tracking error, fees and cash holdings into one number.
3. **A measured bid/ask.** Commission is 0.23%; the spread is unknown and is the     
   number that decides the line.

## 5. Bottom line

**Data: usable but dirty.** The signal survives every cleaning test I can run,  
which is the strongest thing that can be said about a series with 62 impossible  
jumps in it.

**Result: half reliable.** The mean-reversion is a real measurement on ~2,900  
observations. The profit number is not — it is 15 trades against an assumed cost.

Treat the IC as a lead worth 12 months of collection, and treat any P\&L figure as  
unproven until the trade count is at least 40 and the spread is measured.
