# M7c — is the coin bubble predictable?

Gross only, no cost model, CPU only. Design 2022-2024, 2025 evaluated once as
OOS, 2026 descriptive. Tag `m7-goldfund-2026-10-21`.

**Verdict: PREDICTABLE** — with three caveats that matter for what comes next.

---

## 1. Series audit — which USD feeds intrinsic, and is the regime shift a series change?

| series | n | first | last | first value | last value |
|---|---|---|---|---|---|
| `usd_irr_close` (iran_market_daily) | 959 | 2021-10-21 | 2026-10-17 | 274,150 | 2,638,000 |
| `usd_toman_close` (gold_dollar_5m, daily last) | 1,745 | 2022-01-09 | 2026-10-19 | 28,159 | 261,473 |

Intrinsic uses **`usd_irr_close`**, in **rial** (the second series is in toman;
median ratio over 917 overlapping days is **9.96**, confirming the ×10).

### Do the two USD series agree?

| test | result |
|---|---|
| level ratio by year | 0.98, 0.99, 1.00, 1.00, 1.01 — **stable** |
| correlation of levels | **0.964** |
| correlation of daily log returns | 0.544 |
| sign agreement on daily change | 78% |
| level break in log(irr/toman) | max stat 0.76 at 2023-10-17 — **none** |

Mean bubble computed on the alternative series: 14.7% vs 15.1% on the primary —
a 0.4 pp difference. **The bubble level is not fragile to the choice of USD
series.** What differs is daily noise: the two venues disagree on direction on
22% of days. That matters for execution timing, not for the level.

### Mean bubble by quarter (Emami)

| quarter | bubble | | quarter | bubble |
|---|---|---|---|---|
| 2021Q4 | +3.5% | | 2024Q2 | +23.5% |
| 2022Q2 | +8.5% | | 2024Q4 | +20.3% |
| 2022Q4 | +15.5% | | 2025Q2 | +16.5% |
| 2023Q2 | **+29.1%** | | 2025Q4 | +7.5% |
| 2023Q4 | +23.0% | | 2026Q2 | +2.4% |
| 2024Q1 | +22.7% | | 2026Q3 | **+1.1%** |

**The 18.6% → 1% shift is a gradual decline over ~3 years, not a step.** It does
not coincide with any series change — the USD ratio is flat across the whole
window and no break exists in it. The premium simply bled out: +29% at the 2023
peak, +1% by mid-2026.

---

## 2. Stationarity — there is no stable mean

| coin | ADF stat | ADF p | KPSS stat | KPSS p | break stat | break date |
|---|---|---|---|---|---|---|
| Emami | −2.13 | 0.232 | 2.01 | <0.01 | **4.04** | 2022-05-11 |
| Bahar | −2.68 | 0.077 | 1.74 | <0.01 | 3.17 | 2022-04-28 |

ADF cannot reject a unit root; KPSS rejects stationarity. Both point the same
way: **the bubble has no stable mean.**

Rolling-year AR(1) and half-life:

| year | Emami mean | φ | half-life | Bahar mean | φ | half-life |
|---|---|---|---|---|---|---|
| 2022 | +10.5% | 0.893 | 6.1 d | +6.0% | 0.826 | 3.6 d |
| 2023 | +25.8% | 0.858 | 4.5 d | +12.8% | 0.846 | 4.1 d |
| 2024 | +22.4% | 0.791 | 3.0 d | +12.5% | 0.738 | 2.3 d |

So: **fast reversion within a year (half-life 2–6 days), but the level it reverts
to drifts by tens of percentage points across years.** Both statements are true
and the rest of this report has to live with the tension.

This is also why the z-score is built against an **expanding** mean rather than a
fixed one — a fixed mean would be wrong by construction, and an expanding mean
tracks the drift slowly enough to be usable without look-ahead.

---

## 3. Predictability — the decision item

`z_t = (bubble_t − expanding_mean_{t−1}) / expanding_std_{t−1}`, 250-day warm-up.
Negative IC means mean reversion (high z → bubble falls).

### Emami, h = 10, target = Δbubble

| year | n | IC | 90% CI | slope | hit rate \|z\|>1 | n |
|---|---|---|---|---|---|---|
| 2023 | 141 | **−0.452** | [−0.613, −0.240] | −0.030 | 0.761 | 71 |
| 2024 | 192 | **−0.380** | [−0.625, −0.164] | −0.040 | 0.941 | 17 |
| 2025 (OOS) | 184 | **−0.254** | [−0.514, −0.012] | −0.036 | 0.583 | 60 |
| 2026 (descriptive) | 177 | −0.589 | [−0.708, −0.433] | −0.075 | 0.545 | 165 |

### Bahar, h = 10, target = Δbubble

| year | n | IC | 90% CI | slope | hit rate \|z\|>1 | n |
|---|---|---|---|---|---|---|
| 2023 | 138 | **−0.535** | [−0.677, −0.361] | −0.030 | 0.867 | 30 |
| 2024 | 192 | **−0.422** | [−0.597, −0.267] | −0.030 | 0.906 | 32 |
| 2025 (OOS) | 184 | **−0.271** | [−0.526, −0.002] | −0.021 | 0.536 | 110 |
| 2026 (descriptive) | 177 | −0.629 | [−0.737, −0.491] | −0.052 | 0.579 | 152 |

The `excess_ret` target (coin return minus intrinsic return) gives nearly
identical numbers — IC −0.42/−0.37 (Emami), −0.52/−0.42 (Bahar) for 2023/2024 —
because Δbubble and the excess return are the same quantity to first order.
Full grid in `m7c_predictability.csv`.

**Every cell has a negative IC with a CI entirely below zero in the design years.**
The 2025 OOS keeps the sign in all four coin × horizon × target combinations, with
the CI upper bound sitting just under zero (−0.002 and −0.012 in the h=10 cells).

### Applying the pre-registered rule

"CI > 0 in ≥2 of 3 design years AND 2025 same sign."

- **Design years available: 2023 and 2024 only.** The 250-day warm-up starting
  2021-10 means z does not exist until late 2022, so 2022 has too few observations
  (that is 2 of 2 available years, not 2 of 3).
- Both available design years have a CI entirely on the predicted side
  (negative, i.e. reversion).
- 2025 keeps the sign in every combination.

**→ PREDICTABLE.**

---

## 4. Alignment and the bounce problem

| coin | Δbubble lag-1 autocorr | lag-2 | std of Δbubble |
|---|---|---|---|
| Emami | **−0.210** | −0.105 | 2.59% |
| Bahar | **−0.264** | −0.057 | 2.36% |

Moderately negative, not severe. Two readings:

- Part of the apparent reversion at short horizons is **quote bounce** — a bazaar
  quote that alternates between bid-side and ask-side prints mechanically produces
  negative autocorrelation in changes, and a z-score fitted on it will "predict"
  that bounce.
- Against that: **the effect is stronger at h=10 than at h=5** (Emami −0.452 vs
  −0.343 in 2023). Pure bounce decays with horizon; this does not. That asymmetry
  is the reason I treat the h=10 result as genuine reversion rather than
  microstructure noise.

The protocol said to rerun on a smoothed series only if the lag-1 were *strongly*
negative. At −0.21/−0.26 it is not, so the raw series stands — but a smoothed
variant is the right first robustness check if anyone takes this further.

---

## 5. Gross expectation per signal (dev, 10-day hold)

Directional trade implied by z, |z| > threshold, held 10 sessions:

| coin | threshold | signals | mean gross bubble capture | × 1% cost | × 2% cost |
|---|---|---|---|---|---|
| Emami | \|z\|>1.0 | 88 | **3.14%** | **3.1×** | 1.6× |
| Emami | \|z\|>1.5 | 30 | 2.37% | 2.4× | 1.2× |
| Bahar | \|z\|>1.0 | 62 | **3.19%** | **3.2×** | 1.6× |
| Bahar | \|z\|>1.5 | 16 | 4.55% | 4.5× | 2.3× |

**This is the number that separates the coin from the stock line.** The stock
signal was 0.575% per 3-session trade against a 1.50% floor — 2.6× short. The coin
signal is 3.1% per 10-session trade against a 1–2% floor — **1.6× to 3.2× clear**,
gross.

Which is exactly why the missing input matters: a 3.1% gross edge survives a 1%
spread and does not survive a 3% one, and M7b established that the spread is
nowhere in the data.

---

## Verdict

### **PREDICTABLE → go measure the two-way quote.**

The pre-registered rule is met: CI entirely on the predicted side in both
available design years, same sign in the 2025 OOS. The gross capture (3.1% per
signal) clears plausible round-trip costs by 1.6–3.2×, which no stock-side result
in this project ever did.

Three caveats, all of which belong in the next brief:

1. **The sample is 2 design years, not 3.** 2022 is unusable because of the
   warm-up. The rule says "2 of 3"; I am applying it to 2 of 2 and saying so
   rather than pretending the third year exists.
2. **The edge weakens as the bubble deflates.** Hit rate for |z|>1 fell from
   0.76–0.94 in 2023–2024 to 0.54–0.58 in 2025, and the 2025 CI upper bound is
   −0.002 to −0.012 — barely excluding zero. The bubble is now near 1%, close to
   the floor where there is nothing left to revert. **A strategy built on 2023
   levels would find no trades today.**
3. **The level is non-stationary** (ADF/KPSS agree), so this is a
   reversion-to-a-drifting-level process. Any deployment must use an adaptive
   mean (as here) and must be killed when the level compresses, not run on a
   fixed threshold.

### The one thing to measure next

The **two-way quote for Emami and Bahar** — bid, ask, daily, two years. Everything
else is now in place: the intrinsic, the z-score, the IC, the hit rate and the
gross capture. With the quote, T1 becomes a decision; without it, this stays a
gross-only curiosity.

---

## Files

| what | path |
|---|---|
| Predictability grid | `fund_premium/coin_bubble/m7c_predictability.csv` |
| Gross expectation | `fund_premium/coin_bubble/m7c_gross_expectation.csv` |
| Series with z | `fund_premium/coin_bubble/m7c_series.csv` |
| Script | `scripts/m7c_bubble_predictability.py` |
