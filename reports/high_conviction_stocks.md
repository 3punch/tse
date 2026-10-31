# High-conviction stock entries on a gold base — tested

**Rule:** stay in gold by default. Buy the Top-1 stock for 3 sessions only when its
calibrated probability exceeds a high threshold T. Cost 1.5% round trip, entry at
the **next** session's close after the signal.

**Result: the effect is real in the ranking, but it lives in 2022–2023 and the
sample is 7–25 trades. Not deployable; worth one more test.**

---

## 1. The corrected backtest

An earlier version of this test entered on the signal day — a look-ahead bug that
produced −59% to −142% annualised. Entering at i+1 fixes it.

| T | picks | days in stocks | CAGR | excess vs gold | avg trade | win rate |
|---|---|---|---|---|---|---|
| 0.60 | 62 | 15% | 70.0% | −13.4% | 0.87% | 56% |
| 0.70 | 46 | 11% | 79.7% | −3.7% | 1.20% | 57% |
| **0.80** | **25** | 6% | **86.2%** | **+2.8%** | 1.73% | 56% |
| **0.90** | **9** | 2% | **94.2%** | **+10.8%** | 4.90% | 78% |
| **0.95** | **7** | 2% | **95.8%** | **+12.3%** | 6.46% | 86% |

Gold buy-and-hold over the same window: **83.4%/yr**.

**The important pattern is the dose-response**, not any single cell: as the
confidence threshold rises, the average trade improves monotonically —
0.87% → 1.20% → 1.73% → 4.90% → 6.46%. A lucky cell would not do that. It means
the model's probabilities carry real information at the top of the distribution.

## 2. But the sample and the era are the problem

| T | n | mean excess | 90% CI | median | trades beating 1.5% |
|---|---|---|---|---|---|
| 0.80 | 25 | +1.73% | **[−1.35%, +4.71%]** | +1.82% | 14 / 25 |
| 0.90 | 9 | +4.90% | **[−0.07%, +9.04%]** | +5.15% | 7 / 9 |
| 0.95 | 7 | +6.46% | **[+0.55%, +10.87%]** | +6.68% | 6 / 7 |

- At T=0.80 the confidence interval includes zero.
- At T=0.90 it **just** includes zero (−0.07%).
- At T=0.95 it excludes zero — with **seven trades**.

Year distribution of the trades:

| T | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|
| 0.80 | 10 (+1.61%) | 11 (+3.22%) | 2 (+0.33%) | 2 (**−4.52%**) |
| 0.90 | 3 (+3.05%) | 6 (+5.82%) | — | — |
| 0.95 | 1 (+10.34%) | 6 (+5.82%) | — | — |

**At T=0.90 and 0.95, every trade is in 2022–2023.** At T=0.80 the two 2025 trades
lost money. This is the same decay pattern as everything else in the project: the
effect was there, and it stopped.

## 3. Why this does not reopen the stock line

1. **7 to 25 trades.** The CI at the only threshold that excludes zero is built on
   seven observations.
2. **Era concentration.** The effect is a 2022–2023 phenomenon; 2024–2025 shows
   nothing or worse.
3. **The threshold was chosen after seeing the sweep.** T=0.95 was not a prior; it
   is the best cell of five. The monotone dose-response mitigates this but does not
   eliminate it.
4. **It does not fix the mechanism.** The universe still loses to gold; this rule
   simply bets on rare moments when one stock outruns it. It is a timing bet, not
   an edge in the asset class.

## 4. What would make it real

- **A pre-registered threshold and horizon**, evaluated on data after 2026-09-23.
- **At least 40 trades** across at least three calendar years, with the effect
  present in the most recent year.
- **The dose-response replicated out of sample.** If T=0.90 and T=0.95 both beat
  T=0.80 again on new data, the calibration claim is credible.

Until then this is the most interesting thing found in the stock line, and it is
still not a strategy.

## 5. Files

| what | path |
|---|---|
| Probabilities used | `data/processed/oos_proba_h3.parquet` |
| Panel | `data/processed/panel_v2.parquet` |

---

# Appendix — last-2-years holdout test (2024-10-01 → 2026-09-23)

Train: everything up to 2024-09. Test: the 419 sessions after. The model's
probabilities are already walk-forward, and the isotonic calibration for 2025–2026
is fitted on prior years only, so this window is genuinely out of sample.
Gold in the window: **+173.7%/yr**.

| T | picks | days in stocks | CAGR | excess vs gold | avg trade |
|---|---|---|---|---|---|
| 0.55 | 16 | 11% | 194.0% | **+20.3%** | +2.27% |
| **0.60** | **11** | 8% | **201.8%** | **+28.0%** | **+3.07%** |
| 0.65 | 9 | 6% | 183.2% | +9.5% | +2.15% |
| 0.70 | 9 | 6% | 183.2% | +9.5% | +2.15% |
| 0.75 | 4 | 3% | 163.9% | −9.8% | −0.04% |
| 0.80 | 2 | 1% | 155.8% | −18.0% | −4.52% |
| **0.90** | **0** | 0% | 173.7% | 0.0% | — |

## The threshold does not mean the same thing across periods

In 2022–2023 the model produced probabilities above 0.90; in 2024–2026 it **never
does**. So T=0.90 — the threshold that looked best on the full sample — has **zero
trades** in the holdout. A fixed probability cut is not comparable across regimes;
the calibration drifts.

That alone invalidates the earlier "dose-response" reading: the ordering reversed
(high T best in 2022–23, low T best in 2024–26).

## The one honest positive

T=0.60, last two years: **n=11, mean +3.07% per trade, 90% CI [+0.08%, +6.01%]**,
median +2.22%, 7 of 11 beat the 1.5% cost.

By year: 2024 (4 trades, +0.15%), 2025 (6, +3.57%), 2026 (1, +11.83%).

The CI excludes zero — but by 0.08 percentage points, on 11 trades, with the 2024
subset at essentially zero. **This is the strongest evidence produced for the stock
line, and it is still not enough to deploy.**
