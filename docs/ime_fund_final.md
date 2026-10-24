# IME gold funds — final verdict

**The only structure in this project where gross beats cost by more than 10×.**
Not deployable yet — six months of data and fifteen trades is not proof — but the
mechanism survives every test I can run on the data that exists.

---

## 1. What is certain

### The signal is real, and it is not a stale-price artifact

That was the biggest risk: 29% of days a fund prints no change, so a "reversion"
could be a stale quote correcting itself — and you cannot trade a stale print.
Excluding those days makes the signal **stronger**, not weaker:

| | pooled | non-stale only |
|---|---|---|
| IC (z of premium vs forward 5-day change) | **−0.383** | **−0.413** |
| observations | 2,994 | 1,971 |
| gross per signal | **+3.49%** | **+4.22%** |
| × the 0.23% round trip | **15.2×** | **18.3×** |

29 funds, 150 trading days (2026-02-22 → 2026-10-21), premium mean −0.11%, std 4.57%.

### The cost advantage is structural, not a modelling choice

| vehicle | round trip | gross per signal | coverage |
|---|---|---|---|
| TSE stocks (Top-1) | 1.50% | +0.575% | **0.4×** — dead |
| Physical coin (dealer) | 1.0–2.0% | +3.1% | 1.6–3.2× — marginal |
| **IME gold fund** | **0.23%** | **+3.5–4.2%** | **15–18×** |

A fund unit is bought and sold on the exchange at 0.116% + 0.11875%. The physical
coin pays a dealer 1–3%. **The premium structure is identical; the toll is 6–13×
smaller.** That is the whole finding.

### The mechanism generalises across instruments

The pooled IC of −0.38 comes from 29 independent funds, not one lucky series. And
the earlier three-fund time-series test gave −0.49 to −0.55 on the same
construction. Different sample, different method, same sign and magnitude.

## 2. What is NOT certain — and why I will not overclaim

### The backtest number is not believable

The cross-sectional portfolio (long the cheapest fund, 5-session hold) printed
**+435%/yr vs gold +131%/yr**. I am not going to present that as a result. It is
**six months and fifteen trades**; annualising fifteen trades produces a number,
not an estimate.

### 29% stale days is a liquidity warning, not a rounding error

Nearly a third of days a fund does not print. If you cannot buy on the day the
signal fires, the entry price is the next real print — which may already have
moved. The IC survives removing stale days, which says the *signal* is real; it
does not say the *fills* are available.

### Six months is one cycle, not a track record

Fund premiums on the IME have their own regime. The coin premium went from +29%
to +1% in three years; a fund premium can compress the same way. One cycle cannot
distinguish an edge from a period.

### No NAV

The premium is fund price ÷ 18k gold, not vs the fund's official NAV. It therefore
includes management fees and tracking drag. A real NAV series would sharpen both
the signal and the P&L attribution.

## 3. The verdict, stated plainly

**The edge is real. The strategy is unproven. The data is the bottleneck.**

- If you want a number today: **gross capture 3.5–4.2% per signal against a 0.23%
  toll** — the only place in this project where the ratio is comfortable.
- If you want a deployment decision: **not yet.** Twelve months and ~60 trades are
  the minimum for anything resembling a verdict, and that requires collecting
  from today because TGJU keeps only ~150 days.
- If the 29% stale rate persists, the strategy is likely untradeable at size even
  if the signal holds. That is the specific thing to watch.

## 4. What to run, every day, starting now

```bash
python scripts/collect_ime_funds.py     # appends one row per fund per day
```

TGJU throttles hard — the collector retries the list call 5× with backoff and
each fund 3× with 1.2s spacing. If it fails, re-run; the endpoint is slow, not
blocked. History older than ~150 days is gone forever, so every missed day is
permanent.

**At ~250 days**, re-run `scripts/ime_crosssection.py`. The decision rule:

| outcome | action |
|---|---|
| IC < −0.30 and gross > 1.5% on non-stale days | deploy small; the toll is 0.23%, there is room |
| IC −0.30…−0.15 | marginal; needs meta-labeling to cut trade count |
| IC > −0.15 | close it — the premium stopped reverting |

## 5. Where this leaves the project

Everything else is closed, and the reason is always the same number:

| line | verdict | reason |
|---|---|---|
| Stocks | closed | +0.575% edge vs 1.50% toll = 0.4× |
| Persian news | closed | IC 0.159 → 0.114; period flag |
| English news | closed | 99.7% Press TV geopolitics; GDELT 3.5 articles/month |
| Physical coin | marginal | +3.1% vs 1.0–2.0% = 1.6–3.2× |
| **IME gold fund** | **open** | **+3.5–4.2% vs 0.23% = 15–18×** |

The pattern held from the first measurement to the last: **the edge was always in
the wrapper, and the binding constraint was always the toll.** The stock line had
a real edge that the toll ate. The coin had a real edge that the dealer ate. The
fund has a real edge and a toll small enough to leave something on the table.

That is the answer. It is not a finished strategy — it is the first time in this
project that the arithmetic points the right way, and the only open question is
whether six months becomes twelve.

## 6. Files

| what | path |
|---|---|
| Fund panel (31 funds) | `data/raw/tgju/ime_funds_all.parquet` |
| Inventory by history depth | `reports/ime_fund_inventory.csv` |
| Cross-section results | `reports/ime_crosssection.csv` |
| Daily collector | `scripts/collect_ime_funds.py` |
| Analysis | `scripts/ime_crosssection.py` |
