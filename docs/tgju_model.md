# TGJU model — 13.6 years, real data, built and tested

> **Corrected 2026-12-09.** The series previously used here as “18k gold” was
> `gerami`, which is TGJU’s **1-gram coin** (سکه گرمی), not 18k gold per gram.
> The correct key is `geram18`. The table and formula below are corrected;
> result tables produced before this date must be re-run before being quoted.

**What changed:** we finally have an API that works. TGJU publishes daily history
for the whole gold complex, back to 2010. The model below runs on 3,263 real
trading days instead of the 952 we had.

---

## 1. The data (fetched 2026-10-21, `scripts/fetch_tgju.py`)

| indicator | meaning | rows | from | to |
|---|---|---|---|---|
| `sekee` | Emami coin, rial | **4,320** | 2010-04-04 | 2026-10-20 |
| `sekeb` | Bahar coin, rial | 3,515 | 2013-07-22 | 2026-10-20 |
| `coin_blubber` | **TGJU's own published bubble**, rial | 2,012 | 2019-01-05 | 2026-10-20 |
| `geram18` | 18k gold, rial per gram | 3,576 | 2013-07-22 | 2026-12-08 |
| `gerami` | 1-gram coin, rial per coin | 3,419 | 2013-07-22 | 2026-12-08 |
| `mesghal` | gold mesghal | 3,536 | 2013-07-22 | 2026-10-20 |
| `price_dollar_rl` | USD/IRR | 3,982 | 2011-11-26 | 2026-10-20 |
| `ons` | gold spot, USD/oz | 12,171 | 1979-12-26 | 2026-10-20 |

Endpoint: `https://api.tgju.org/v1/market/indicator/summary-table-data/{key}`,
which returns `[open, low, high, close, change, change%, gregorian, jalali]`.
Saved to `data/raw/tgju/*.parquet`.

**Validation.** Our computed premium (coin ÷ melt, melt = `ons/31.1035 × usd ×
7.3197`) matches TGJU's own published bubble with **corr 0.9764 and mean
difference +0.01%** over 1,973 overlapping days. The premium is not our
construction — it is their number.

### What TGJU does **not** publish

`sekee_buy`, `sekeb_buy` exist as endpoints but return **1 stale row** (dated
29 May); `sekee_sell`, `coin_buy`, `coin_sell` return HTTP 500. **There is no
bid/ask for coins in this API.** The spread remains the one missing input.

## 2. The model

```
coin  = sekee / 7.3197          (rial per gram of fine gold)
18k   = geram18 / 0.750         (rial per gram of fine gold)
spread = log(coin / 18k)        unit-free relative value
signal = spread_t - spread_{t-60} > 0  -> hold the coin, else hold 18k
rebalance weekly, cost charged on the switch
```

Both legs are gold, so the numeraire cancels. The benchmark is holding 18k,
which is the gold leg.

## 3. Results, 2013-07 → 2026-10 (13.6 years)

| config | CAGR | gold CAGR | **excess/yr** | Sharpe | MaxDD | switches/yr |
|---|---|---|---|---|---|---|
| momentum w20 @0.5% | 45.1% | 45.6% | **−0.5%** | 1.20 | −40.5% | 11.8 |
| momentum w20 @1.0% | 40.9% | 45.6% | **−4.7%** | 1.11 | −41.4% | 11.8 |
| **momentum w60 @0.5%** | 50.6% | 45.6% | **+5.1%** | 1.31 | −34.9% | 6.1 |
| **momentum w60 @1.0%** | 48.4% | 45.6% | **+2.8%** | 1.26 | −36.7% | 6.1 |
| value w250 @0.5% | 47.9% | 45.6% | +2.3% | 1.28 | −40.8% | 2.8 |
| value w250 @1.0% | 46.9% | 45.6% | +1.3% | 1.26 | −41.1% | 2.8 |

**The honest headline: +2.8%/yr over gold at a 1% spread, +5.1% at 0.5%.**
Not a transformation — a modest, real edge on top of a 45.6%/yr benchmark.

Note the Sharpe column: 1.1–1.3 for winners *and* losers. That is because the
strategy is always 100% in gold, which has a high Sharpe by itself. **Sharpe
does not discriminate here; only the excess does.**

## 4. Year by year (momentum w60 @1%)

| year | strategy | gold | excess | switches |
|---|---|---|---|---|
| 2013 | −18.7% | −23.9% | +5.2 | 2 |
| 2014 | −5.1% | −1.9% | −3.2 | 13 |
| 2015 | −14.5% | −0.8% | −13.8 | 12 |
| 2016 | +26.5% | +18.5% | +8.0 | 7 |
| 2017 | +27.7% | +39.1% | −11.4 | 12 |
| 2018 | +180.8% | +129.5% | **+51.2** | 12 |
| 2019 | +40.7% | +42.6% | −2.0 | 7 |
| 2020 | +153.4% | +154.7% | −1.3 | 11 |
| 2021 | +11.5% | −1.7% | +13.2 | 7 |
| 2022 | +25.2% | +78.0% | **−52.9** | 21 |
| 2023 | +24.6% | +45.2% | −20.6 | 11 |
| 2024 | +45.9% | +46.9% | −1.0 | 14 |
| 2025 | +182.2% | +149.1% | +33.0 | 12 |
| 2026 | +38.9% | +74.3% | **−35.4** | 19 |

64% of years positive, but the distribution is wide: +51% in 2018, −53% in 2022,
−35% in 2026. This is a strategy that wins by being right about the premium's
direction at cycle turns and pays for it when the premium trends against it.

## 5. What this changes, and what it does not

**Changes:** we now have 13.6 years instead of 5, an independent validation of the
premium against TGJU's own published bubble, and turnover of 6 switches/year
instead of 31. The strategy survives a 1% spread over a full cycle — it did not
before.

**Does not change:** the spread is still unmeasured, and the result is still
window-sensitive. The 20-day window **loses** (−4.7%/yr at 1%); the 60-day wins
(+2.8%). I chose 60 after seeing both. That is exactly the selection bias that
produced the fake 4% alpha in the stock line, and it must be treated as a risk,
not a feature.

**2026 is −35%.** The premium has compressed to +2.8% and the momentum rule has
nothing to work with. A model fitted on 2013–2024 would be losing money today.

## 6. What is still missing, and what I would do

1. **The coin bid/ask.** Fourteen phone calls. At 0.5% this is +5.1%/yr; at 1%
   +2.8%; at 2% it is negative. Nothing else in the project has this leverage.
2. **A pre-registered window.** Pick 60 days now, on 2013–2021 only, and never
   change it. That converts the window choice from a bias into a decision.
3. **Bahar as a second signal.** `sekeb` has 3,515 days and a separate premium;
   two instruments double the number of independent switches.
4. **A kill switch.** Stop trading when the premium falls below ~2% — there is
   nothing left to arbitrage, and 2026 shows what happens if you keep going.

## 7. Files

| what | path |
|---|---|
| Raw TGJU series (7) | `data/raw/tgju/*.parquet` |
| Computed premium | `data/raw/tgju/coin_premium.csv` |
| Daily model output | `fund_premium/wrapper_model_daily.csv` |
| Annual table | `fund_premium/wrapper_model_annual.csv` |
| Fetcher | `scripts/fetch_tgju.py` |
| Model | `scripts/wrapper_model.py` |
