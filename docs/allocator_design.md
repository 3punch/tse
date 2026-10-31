# Design — the three-way allocator (stocks / gold / USD)

Locked by the user on 2026-10-22:
1. exit on score deterioration **plus** a hard stop
2. on rotation, choose freely between gold, USD, or another stock
3. **no maximum holding period**

---

## 1. The core idea: one unit for everything

The reason the previous models could not compare stocks with gold is that they
measured different things. This one measures **everything as expected excess
return over gold, over the next 3 sessions**:

| asset | score | meaning |
|---|---|---|
| stock *i* | `E_i = 4.5·p_i − 1.5` (%) | from the calibrated probability of the triple barrier (+3% / −1.5% / 3 sessions) |
| gold | `E = 0` | the numeraire, by definition |
| USD | `E_usd = 0.5 × (r_usd20 − r_gold20) / 20 × 3` | half of the 20-day relative momentum, scaled to 3 sessions |

Everything is in the same unit, so `argmax` is meaningful. **USD is measured against
gold, not against the rial** — otherwise the comparison is between two different
questions.

## 2. The daily loop (at the close of session t, using data ≤ t)

```
1. score all 20 stocks  -> E_i
2. score gold           -> 0
3. score USD            -> E_usd
4. best = argmax(E_i, 0, E_usd)
5. if best == current: hold
   else:
     a. hard stop:  if holding a stock and its excess vs gold since entry < -4%  -> SELL
     b. cost gate:  switch only if  E_best - E_current  >  switching cost
6. execute at the open of t+1
```

## 3. Why each rule exists

**The cost gate is the important one.** Without it the allocator churns: a 0.1%
improvement in expected return is not worth paying 1.5% to capture. The gate is
literally `E_best − E_current > cost`, which is the same principle that killed every
other strategy in this project — applied *before* the trade instead of after.

**The hard stop is not the model's opinion.** It is a risk control. The user chose
"no maximum holding", which means a bad position can live for months if the model
keeps liking it. The −4% stop caps that.

**No max holding** means the model must be able to say "still the best" every day.
That is the point: the exit is a decision, not a clock.

## 4. Switching costs (explicit)

| switch | cost | why |
|---|---|---|
| stock ↔ gold | **1.50%** | 0.625% sell + 0.875% buy, TSE fee schedule |
| stock ↔ USD | **2.00%** | stock leg + currency spread |
| gold ↔ USD | **1.00%** | currency spread, both sides |
| same asset | 0 | no trade |

These are assumptions and will be stress-tested at 1.5× and 2×.

## 5. What is deliberately NOT in the model

- **No leverage, no shorting.** The mandate.
- **No rotation to a second stock while holding one** unless the score gap clears
  the cost gate — otherwise it is churn.
- **No maximum holding period.** The user's choice; the hard stop substitutes.
- **No daily re-fitting.** The stock model stays the existing walk-forward h3; the
  allocator is a rule on top of it.

## 6. What would make this fail

Stated in advance:

1. **The cost gate blocks everything.** If `E_best − E_current` never clears 1.5%,
   the allocator holds gold forever and the result is gold.
2. **The USD score is noise.** 20-day momentum between gold and USD was already
   tested as a standalone switch and lost. Here it only matters when it beats both
   other options by more than 1%, which is rarer.
3. **The hard stop fires on noise.** A −4% stop against gold over a 3-session
   horizon may trigger on ordinary volatility, turning a winner into a loser.
4. **No cap means one bad position dominates.** If the model locks onto a stock in
   a downtrend, the stop is the only exit and it will keep re-entering.

## 7. Success criteria, fixed now

| metric | threshold |
|---|---|
| net CAGR vs gold, full dev period | > +3%/yr |
| positive in ≥ 4 of 6 calendar years | required |
| MaxDD | < 35% |
| switches per year | < 25 |
| walk-forward (window chosen on prior data only) | must stay positive |

If the walk-forward turns negative, the result is a fitting artefact and the design
is rejected — the same test that killed the wrapper.

---

# Implementation result — the design as agreed does NOT beat gold

Built exactly as specified: exit on score + −4% hard stop, free rotation among
stocks/gold/USD, no maximum holding, cost gate before every switch.

| variant | CAGR | gold | excess | MaxDD | switches/yr |
|---|---|---|---|---|---|
| re-decide daily | 54.7% | 83.4% | **−28.7%** | −76.9% | 138 |
| **re-decide every 3 sessions** | **78.6%** | 83.4% | **−4.8%** | −56.7% | 51 |
| re-decide every 5 sessions | 67.9% | 83.4% | −15.5% | −41.0% | 31 |
| every 3 sessions, cost ×1.5 | 70.5% | 83.4% | −12.9% | −59.6% | 50 |
| every 3 sessions, cost ×2 | 59.6% | 83.4% | −23.8% | −65.6% | 50 |

Year by year (every 3 sessions, 1× cost):

| year | strategy | gold | excess |
|---|---|---|---|
| 2021 | +17.7% | +17.7% | 0.0 |
| 2022 | +14.6% | +46.0% | **−31.3** |
| 2023 | +31.2% | +50.2% | **−19.0** |
| 2024 | +56.6% | +94.8% | **−38.3** |
| 2025 | +182.3% | +169.1% | +13.3 |
| 2026 | +149.3% | +64.3% | **+85.0** |

## Diagnosis — three concrete faults

**1. The model's score is too noisy to re-decide on.** A 3-session model re-scored
every session flips its top pick constantly; 138 switches/year at 1.5% each is
207%/yr of drag. Re-deciding every 3 sessions cuts it to 51 but does not fix it.

**2. The cost gate is set at the wrong level.** `E_best − E_current > cost` with
`E = 4.5p − 1.5` means a stock only qualifies when `p > 0.67`. In practice the
maximum score across 20 names sits near that boundary, so the gate oscillates
between blocking and admitting — the worst possible regime for a threshold.

**3. USD contributes nothing but churn.** The gold-vs-USD momentum score was
already tested standalone and lost. Inside the allocator it only adds switches.

## What the design needs, concretely

1. **Hysteresis on the score, not on time.** Enter when `E > +1.5%`, exit only when
   `E < −0.5%`. The gap is what stops the flip-flopping; a wider band than one cost.
2. **Raise the gate to 2× the round trip.** If a switch does not promise 3%, it is
   not worth the risk of being wrong.
3. **Drop USD to a tie-breaker.** Only hold USD when both the stock score and gold's
   own trend are negative — otherwise gold.
4. **Minimum holding of 3 sessions** (not a maximum). It matches the model's horizon
   and stops the daily re-think.

None of these is a tuning knob; each removes a specific, identified fault.

---

# Intraday version — built, and mathematically impossible

The user's design was implemented in full: 22 assets (20 stocks + gold + USD) on
5-minute bars, a 1-hour CatBoost model, weights straight from the score (softmax),
no trade cap, cost gate as the only brake.

**Panel:** 1,067,262 bars, 22 assets, 1,936 sessions, 2021-03-27 → 2026-10-19.
**Model:** 715,768 out-of-sample scored bars across 64,647 timestamps.

## Every gate level ends in ruin

| min turnover to rebalance | rebalances | terminal wealth | gold |
|---|---|---|---|
| 0.30 | 10,316 | **0.0000** | 20.85× |
| 0.50 | 4,242 | **0.0000** | 20.85× |
| 0.70 | 2,776 | **0.0000** | 20.85× |
| 0.90 | 2,199 | **0.0000** | 20.85× |
| 1.20 | 1,664 | **0.0000** | 20.85× |

## Why — the arithmetic, once

```
cost per rebalance  = 1.5% x turnover
1,664 rebalances    = 1,664 x 1.5% x ~1.0  =  2,496% of the portfolio
```

A portfolio cannot pay 2,496% in costs. Even the strictest gate still rebalances
**1,664 times**, roughly once per session. The gate is not too loose — the design
is asking to trade far more often than a 1.5% toll permits.

## The cost ceiling, stated plainly

| rebalances per year | cost at 100% turnover | verdict |
|---|---|---|
| 5,000 (intraday) | 7,500% | ruin |
| 500 | 750% | ruin |
| 100 | 150% | ruin |
| **24 (monthly)** | **36%** | survivable if the edge is > 36% |
| **12** | **18%** | survivable |

**The maximum viable rebalancing frequency in this market is monthly, not hourly.**
That is not a modelling opinion; it is 1.5% × frequency.

## What survives from the design

The parts that cost nothing and are genuinely useful:

1. **22-asset scoring.** Gold and USD scored on the same scale as stocks works, and
   the panel is built.
2. **Weights from the score.** The softmax allocation is implementable; it just
   cannot be re-solved every five minutes.
3. **Intraday evaluation.** Watching every 5 minutes costs nothing. Only *trading*
   is expensive.

## What the design must become

**Evaluate intraday, execute monthly.** The 1-hour model can flag "something is
wrong" between rebalances, but the execution clock has to be monthly or the
strategy pays more in tolls than any signal can earn.

The 3-day model is the only one whose horizon matches a survivable execution
frequency. The 1-hour model is useful as a *risk monitor*, not as a trade trigger.
