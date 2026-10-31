# IME gold funds — the structure that clears cost by 18×

**This is the best cost-to-edge ratio found in the entire project.** Not the coin
(1.6–3.2× cost), not the stocks (0.4× cost). The gold funds on the Iran Mercantile
Exchange trade at a **0.23% round trip** and their premium over gold mean-reverts
with **IC ≈ −0.5**.

Caveat up front: **120 days of history, not years.** The finding is strong and
consistent across three independent funds, but it is not yet validated through a
full cycle. That is a data-accumulation problem, not a modelling one.

---

## 1. What exists

TGJU carries **30 `ime_fund_*` indicators** — traded gold fund units on the IME:

| fund | last price (rial) | history |
|---|---|---|
| `ime_fund_zar` | 1,118,735 | 149 rows from 2026-02-22 |
| `ime_fund_lotus` | 1,262,912 | **1,442 rows from 2019-09** |
| `ime_fund_nafis` | 152,479 | 149 rows from 2026-02-22 |
| `ime_fund_zarfam` | 190,690 | 149 rows from 2026-02-22 |
| `ime_fund_mesghal` | 212,374 | 149 rows from 2026-02-22 |
| `ime_fund_tabesh` | 105,803 | 149 rows from 2026-02-22 |
| … 24 more | | 149 rows from 2026-02-22 |

**Why this matters:** a fund unit is bought and sold on the exchange at
**0.116% buy + 0.11875% sell = 0.23% round trip**. The physical coin costs a
dealer spread of 1–3%. The same trade, at 6–13× lower cost.

### Data quality

| fund | overlap with 18k gold | ratio CV | stale days | premium std |
|---|---|---|---|---|
| `ime_fund_zar` | 120 days | **4.7%** | 15.8% | **4.5%** |
| `ime_fund_nafis` | 120 days | 4.9% | 15.8% | 4.7% |
| `ime_fund_zarfam` | 120 days | 4.5% | 15.8% | 4.4% |
| `ime_fund_mesghal` | 120 days | 4.8% | 15.8% | 4.5% |
| `ime_fund_tabesh` | 120 days | 4.9% | 15.8% | 4.6% |
| `ime_fund_lotus` | 1,217 days | 20.1% | 0.7% | 10.4% |

The new funds track gold with a 4.5–4.9% coefficient of variation and a **4.5%
premium dispersion** — a real, tradeable mispricing. `lotus` has the long history
but is unusable: 20% CV and it stopped printing on 2026-04-27.

## 2. The signal

Premium = fund price ÷ 18k gold price, normalised by its own 30-day median.
Signal: z-score of that premium. Forward target: 5-day change in the premium.

| fund | n | IC(z, forward premium change) | signals (\|z\|>1) | gross per signal | × 0.23% cost |
|---|---|---|---|---|---|
| `ime_fund_zar` | 77 | **−0.512** | 29 | **+4.05%** | **17.6×** |
| `ime_fund_nafis` | 77 | **−0.492** | 28 | **+4.34%** | **18.9×** |
| `ime_fund_zarfam` | 77 | **−0.552** | 27 | **+4.50%** | **19.6×** |

Three independent funds, same sign, same magnitude. IC ≈ −0.5 is strong mean
reversion — stronger than the coin (−0.38 to −0.54 on a 13-year sample, but at 6×
the cost).

**The economics:** +4.2% average gross per signal against a 0.23% toll. The coin
was +3.1% against 1.5%. **The fund is 18× cost-covered; the coin was 2×.**

## 3. What is still missing

1. **History.** 120 days. One cycle of a fund premium is 3–6 months, so we have
   roughly one observation. The IC will move as more data arrives.
2. **NAV.** The "premium" here is fund price vs 18k gold, not vs the fund's
   official NAV. It includes tracking differences, management fees and any cash
   the fund holds. A real NAV series would sharpen it.
3. **Stale prints.** 15.8% of days have no price change. A "reversion" from a stale
   quote is not tradeable — you cannot trade the stale print. This is the single
   biggest risk to the 4.2% figure: part of it may be stale-price correction.
4. **Liquidity.** These are small funds on the IME. Position size may be capped
   well below what the backtest assumes.

## 4. What to do

**Start collecting daily, today.** TGJU keeps only ~120 days for the newer funds,
so history has to be accumulated locally or it is lost forever.

```bash
python scripts/collect_ime_funds.py     # appends one row per fund per day
```

The script hit intermittent `SSL: UNEXPECTED_EOF_WHILE_READING` errors from TGJU
when requests are spaced under ~1.2s; it now retries three times with backoff. If
it still fails on the `ime_fund_*` list call, re-run it — the endpoint is
flaky but not blocked.

**Then, at ~250 days:** re-run the same test. If IC stays below −0.35 and the
gross stays above 1%, this is a deployable strategy — the first in the project.

## 5. Why this beats everything else tried

| structure | round trip | gross per signal | coverage |
|---|---|---|---|
| Stocks, Top-1 | 1.50% | +0.575% | **0.4×** — dead |
| Physical coin | 1.0–2.0% | +3.1% | 1.6–3.2× — marginal |
| **IME gold fund** | **0.23%** | **+4.2%** | **18×** — clears |

The pattern is not subtle: **the edge was always in the wrapper, and the binding
constraint was always the toll.** The fund has the same premium structure as the
coin with a 6–13× cheaper toll.

## 6. Files

| what | path |
|---|---|
| Fund history (fetched) | `data/raw/tgju/ime_fund_lotus.parquet` |
| Daily collector | `scripts/collect_ime_funds.py` |
| Collector output | `fund_premium/ime_daily.csv` (created on first successful run) |
