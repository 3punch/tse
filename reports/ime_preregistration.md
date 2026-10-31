# PRE-REGISTRATION — IME gold fund premium test

**Written:** 2026-10-22 14:15 Tehran, before the 250-day dataset exists.
**Purpose:** to fix every choice before there is enough data to be tempted to
search, because the stock line's fake +10.9% and the wrapper's fake +2.8%/yr were
both produced by choices made after seeing results.

Nothing in this file may be edited after the first evaluation run. If a change is
needed, write a new file with a new date and report both.

---

## 1. The hypothesis

The premium of an IME gold fund over its gold backing mean-reverts. Buying the
most discounted fund and holding for a fixed period captures part of that
reversion, and the 0.23% exchange commission is small enough to leave a margin.

**This is falsifiable.** It dies if the premium stops reverting (IC → 0) or if the
real spread eats the capture.

## 2. Data and sample

| item | specification |
|---|---|
| Source | TGJU `ime_fund_*` history endpoint |
| Universe | every fund with ≥120 observations in the window |
| Panel | 2026-02-22 → evaluation date (~250 sessions) |
| Exclusions | `ime_fund_lotus` (dead since 2026-04-27, ratio CV 20%) |
| Frequency | daily closes |

## 3. Signal — fixed, no search

```
ratio_t   = fund_close_t / gold_18k_t
prem_t    = ratio_t / rolling_median(ratio, 30)_t - 1
z_t       = (prem_t - rolling_mean(prem, 30)_t) / rolling_std(prem, 30)_t
```

- Window **30**, not searched.
- Entry: **z < −1.0** (fund is cheap relative to its own recent level).
- Selection: the **single lowest z** among qualifying funds.
- Hold: **exactly 5 sessions**, then exit to gold.
- No overlapping positions. No leverage. No shorting.
- If no fund qualifies on a day, hold gold.

**No other parameter may be varied.** Not the window, not the z threshold, not the
holding period. If any is changed, the result is not this test.

## 4. Execution and cost

| item | specification |
|---|---|
| Entry | next session **open** after the signal (not the signal close) |
| Exit | close of the 5th session after entry |
| Commission | 0.116% buy + 0.11875% sell = **0.23475% round trip** |
| Spread | **must be added separately** — see §6 |
| Stale-print rule | if the entry-day price equals the prior close, **skip the trade** |

The stale-print rule is part of the protocol, not an optimisation: a fund that did
not print cannot be bought at that price.

## 5. Decision gate — fixed now

Evaluate on the full ~250-session panel, non-stale observations only.

| metric | PASS | MARGINAL | FAIL |
|---|---|---|---|
| pooled rank IC (z vs forward 5-day premium change) | **< −0.30** | −0.30 … −0.15 | > −0.15 |
| gross capture per signal | **> 1.5%** | 0.75% … 1.5% | < 0.75% |
| number of trades | ≥ 40 | 25–40 | < 25 |
| share of stale days | < 20% | 20–30% | > 30% |

**Deploy small only if all four are in PASS.** Any single FAIL closes the line.
MARGINAL means "needs meta-labeling to cut trade count" — not "deploy anyway".

## 6. The one measurement that must precede any deployment

**The real bid/ask on 2–3 of the most liquid funds.** The 0.23% commission is a
rate card, not a measured cost. Every other line in this project was decided on a
measured cost; this one must be too.

| measured round trip | consequence |
|---|---|
| ≤ 0.5% | gross 3.5% → net ~3.0%: deploy |
| 0.5–1.5% | net 2.0–3.0%: deploy small |
| 1.5–3.0% | net 0.5–2.0%: marginal, needs more evidence |
| > 3.0% | **close the line** |

Record `date, fund, bid, ask, source` in `fund_premium/quotes.csv`.

## 7. What will make me abandon this line

Stated in advance so it cannot be rationalised later:

1. Pooled IC above −0.15 on the 250-day panel.
2. Measured round-trip spread above 3%.
3. Stale-day share above 30% on a panel longer than 200 days — the fills are not
   there regardless of the signal.
4. The premium compressing to near zero and staying there (as the coin premium did
   from 2023 to 2026), which removes the thing being traded.

## 8. Reporting rules

- The IC is computed on **all non-stale observations**, not on the traded subset.
- The P&L is reported with **its trade count** in the same sentence, always.
- If the P&L is annualised from fewer than 30 trades, the annualised figure is not
  quoted at all — only the cumulative return and the trade count.
- No threshold, window, or holding period is reported as "best". Only the
  pre-registered one is reported.

## 9. Current status at the time of writing

| item | value |
|---|---|
| panel length | 150 sessions (not 250) |
| funds | 29 |
| pooled IC (all / non-stale) | −0.383 / −0.413 |
| gross per signal | +3.49% / +4.22% |
| realised trades in the 150-day backtest | **15** |
| measured spread | **none** |
| verdict today | **PROMISING, UNVALIDATED — do not quote as a result** |

The 15-trade backtest printed +435%/yr. That number is in the project only as an
example of what small samples do, and must never be cited as a finding.
