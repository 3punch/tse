# M7b — Emami / Bahar coin bubble

Descriptive only. No strategy, no simulation, no new models. Dev = 2021-2024;
2025+ appears once, in §3, because the brief asks about the closure specifically.

Tag `m7-goldfund-2026-10-21` · `fund_premium/coin_bubble/`

---

## 1. Intrinsic value

```
intrinsic_t = gold_ounce_usd_t × usd_irr_t × (fine_gold_g / 31.1035)
bubble_t    = coin_price_t / intrinsic_t − 1
```

Same-day close alignment on `iran_market_daily.parquet` (1,417 days,
2021-10-21 → 2026-10-18), which carries `gold_ounce_usd_close`,
`usd_irr_close`, `coin_emami_irr_close` and `coin_bahar_irr_close` on one row.

**Gold content: 7.3197 g fine gold per coin** (8.133 g gross × 0.900 purity).

**Source, stated honestly: this is the standard CBI coin specification, not a
figure I verified against an official document in this environment.** I could not
reach tsetmc or fipiran (both 403) to confirm the mint specification.

What that assumption can and cannot do to the result:

- It scales `intrinsic` by a constant. If the true content were 7.00 g instead of
  7.32 g, every bubble level shifts by ~+4.6 pp and every **change** scales by
  0.956 — a 4% effect on the movement statistics in §4. The levels in §2 are
  therefore soft; the episode counts are robust.
- Bahar is computed with the same weight, which is the standard spec for both
  coins. If Bahar's minting differs, its level shifts but its dynamics do not.

---

## 2. Distribution and persistence (dev 2021-2024)

| | Emami | Bahar |
|---|---|---|
| days | 584 | 582 |
| mean | **+18.6%** | +9.9% |
| median | +21.3% | +10.3% |
| std | 8.95% | 5.50% |
| p05 / p95 | +2.0% / +30.4% | +0.3% / +17.3% |
| min / max | −1.6% / +41.5% | −4.0% / +32.3% |
| AR(1) | **0.949** | 0.885 |
| OU φ | 0.946 | 0.882 |
| **OU half-life** | **12.5 days** | **5.5 days** |
| share of days \|bubble\| > 3% | **91.6%** | 84.4% |
| runs above 3% | 10 | 12 |
| mean run length | 9.5 days | 11.5 days |

Two things stand out:

1. **The coin trades at a large, persistent premium to melt** — +18.6% on average
   for Emami. This is not noise around zero; it is a level, and 92% of dev days
   sit above 3%.
2. **It mean-reverts slowly.** Half-life 12.5 days (Emami), 5.5 days (Bahar), with
   AR(1) 0.95. That is a genuine, measurable mean reversion — but a slow one, and
   it re-centres as much as it reverts.

---

## 3. Around the 2026-02-28 → 05-19 closure (descriptive, outside dev)

| date | Emami price | intrinsic | bubble |
|---|---|---|---|
| 2026-02-21 | 1,999,900,000 | 1,976,852,581 | +1.2% |
| 2026-02-24 | 2,000,100,000 | 1,986,899,645 | +0.7% |
| … 80-day closure … | | | |
| 2026-06-08 | 1,829,900,000 | 1,806,076,731 | +1.3% |
| 2026-06-10 | 1,810,100,000 | 1,713,504,972 | +5.6% |

**No dislocation.** The bubble sat at 0.7–1.2% before the closure and 1.3–5.6%
after it; the coin price fell with intrinsic rather than gapping away from it.
The closure does not create a coin-bubble opportunity, and it does not break the
series.

Note the level here (~1%) is far below the 2021-2024 average of +18.6%. The
premium regime changed; that matters for any strategy and is one more reason not
to build one from this sample.

---

## 4. Price definition and realizable cost

**Is the coin price a tradable quote?** It is a **bazaar quote** — the daily
close of the Tehran physical market as published by the aggregator, not a
TSETMC order-book price for a listed instrument.

**Is there a bid/ask or spread proxy in the file?** **No.** The file carries OHLC
per series; the high-low range is an *intraday movement* proxy, not a spread:

| | median H-L | p95 H-L |
|---|---|---|
| Emami | 1.09% | 4.41% |
| Bahar | 0.87% | 3.99% |

A median 1.09% intraday range tells you the quote moves about a percent within a
day. It tells you nothing about what a dealer would charge you to cross. **The
realizable round-trip cost is therefore unmeasured**, and no bid/ask, dealer
margin, or physical-delivery friction is recorded anywhere in this dataset.

### Break-even bubble moves (dev, non-overlapping 10-day blocks)

Fixed grid, 57 blocks per coin, so every threshold shares the same denominator:

| round-trip cost | Emami: blocks exceeding | share | per year | Bahar: blocks | share | per year |
|---|---|---|---|---|---|---|
| 0.5% | 53 / 57 | **93.0%** | 21.8 | 50 / 57 | 87.7% | 20.6 |
| 1.0% | 48 / 57 | **84.2%** | 19.7 | 42 / 57 | 73.7% | 17.3 |
| 2.0% | 33 / 57 | **57.9%** | 13.6 | 34 / 57 | 59.6% | 14.0 |

Read this carefully: **these are movements, not profits.** A 10-day window in
which the bubble moved more than 2% is a window in which a correctly-timed trade
*could* have captured something — not one in which it did. The direction of the
move is unknown ex ante, and the strategy question is deliberately out of scope.

---

## 5. Verdict

### **COST UNMEASURABLE**

Not because the signal is absent — it is unusually present. The coin bubble
clears 1% within ten days in **84% of blocks** (Emami) and 74% (Bahar), and 2% in
~59% of blocks. Those are large numbers by the standards of everything else in
this project (M6 measured a 0.575% per-trade stock edge against a 1.50% toll).

It is unmeasurable because the one input that decides the question — **the
bazaar bid/ask spread** — does not exist in this dataset, and the H-L range is
not a substitute for it. On a physical-market instrument the spread is dealer-set
and can easily be 1–3%, which would swallow the entire edge; it could also be
0.3%, which would leave plenty. **I cannot tell which, and guessing would be the
same mistake as the Ayar synthetic series.**

### What would settle it

One number: **the two-way quote (bid and ask) for Emami and Bahar, daily, for
two years.** With it, the break-even table above becomes a decision rule and T1
becomes testable. Without it, every strategy built on this series would be
assuming its own answer.

### Secondary observation worth recording

The premium regime is **not stable**: +18.6% average over 2021-2024, ~1% in
2026. A strategy calibrated on the dev period would have been short the bubble
through a structural shift. Any future test must treat the premium level as
regime-dependent, not as a constant to revert to.

---

## Files

| what | path |
|---|---|
| Series (price, intrinsic, bubble) | `fund_premium/coin_bubble/coin_bubble_series.csv` |
| Descriptives | `fund_premium/coin_bubble/coin_bubble_descriptives.csv` |
| Break-even episodes | `fund_premium/coin_bubble/coin_bubble_breakeven.csv` |
| Assumptions (gold content) | `fund_premium/coin_bubble/assumptions.json` |
| Script | `scripts/m7b_coin_bubble.py` |
