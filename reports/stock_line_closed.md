# Stock line — CLOSED

Date: 2026-10-21. Supersedes the open questions in M6. Applies to every
stock-selection variant built in this project: M3 (A2, news, h3, h10),
M5 (L1, L2, L3, L4, L6), and the M0 baselines.

---

## 1. What was actually established

The measurement that settles it (M6b §2, dev 2022-2025, 843 decision sessions):

| component | mean per 3 sessions | t-stat | 90% CI |
|---|---|---|---|
| universe vs gold (equal-weight 20 names) | −0.438% | −1.64 | [−0.87%, +0.01%] |
| **Top-1 vs equal-weight universe** | **+0.575%** | **4.51** | **[+0.35%, +0.77%]** |
| Top-1 vs gold | +0.138% | 0.45 | [−0.38%, +0.63%] |

Two facts, both true:

1. **The cross-sectional alpha is real.** +0.575% per three sessions against the
   equal-weight universe, t = 4.51, confidence interval entirely above zero,
   stable across 2022-2025 and confirmed on the 2026 holdout (IC 0.245 after
   removing the reopening). This is not noise and not a calendar artifact.
2. **It is not harvestable.** The round trip costs 1.50% (1.25% fees + two
   slippage legs at 10% participation). The alpha is 0.575%. It is **2.6×
   short**, and the shortfall is structural, not a tuning problem.

The gap does not close anywhere in the parameter space that was tested:

| lever | best result | still short by |
|---|---|---|
| horizon 1-20 days | +0.27% per trade (h=2) | 5.6× |
| threshold / quantile | every setting negative net | — |
| rank objective (YetiRank) | IC +0.009, turnover ×2.2 | — |
| feature block | IC +0.004 | — |
| seed ensemble | not run (variance only, cannot add edge) | — |
| sleeve 20/30/50% | −1.2% / −1.9% / −3.7% net | monotone: smaller is less bad |
| cost gate k=1.5/2.0 | trades 4 times / never | — |
| liquidity filter | −9.6% net | — |

And the second half of the equation is worse than the first: **the universe
itself lost to gold** (−0.438% per three sessions, i.e. gold beat the
equal-weight portfolio over 2022-2025). A long-only book inside a losing asset
class cannot be rescued by stock selection that earns 0.58% per trade against a
1.50% toll.

## 2. Why this is a close, not a pause

The usual reasons to keep going have each been checked and eliminated:

- **Not a leakage problem.** Purge and embargo audited for every model (M6b §3);
  one violation found (L3), repaired, and the conclusion did not change.
- **Not a data problem.** Band, reference price and 35 reopening gaps corrected
  in M0; the holdout IC survives removal of the 80-day closure (92% of it).
- **Not a selection-bias problem.** Under the pre-registered M5 protocol, with
  entry at the next open and a rule fixed in advance, the M3 result (+7% net)
  disappeared entirely.
- **Not a model problem.** Three model families (binary barrier, rank target,
  feature-expanded), two horizons, one ensemble design — all land in the same
  place, and the best of them has IC 0.116 with negative net.
- **Not a sizing problem.** Sizing scales the loss; it cannot create a return.

What is left is arithmetic: a 0.58% edge against a 1.50% toll. That ratio does
not change with better features, more seeds, or a cleverer allocator.

## 3. What is *not* being closed

- **The gold-fund premium/discount line.** It is a convergence trade, not a
  forecast: the edge is the size of the mispricing (commonly 1-3% on Iranian gold
  funds), which is the same order as the cost, and it does not depend on the gold
  trend. It was never tested because the data does not exist in this project
  (M6 §6: no price+NAV pair; the cached `Ayar_etf.csv` is a synthetic
  100-anchored series, not a quote).
- **The infrastructure.** The data pipeline, the purged walk-forward, the
  execution simulator, the calibration and the diagnostics are all sound and
  reusable. They are the reason the negative result is trustworthy.

## 4. If the stock line is ever reopened

Three preconditions, all of them about data rather than modelling:

1. **A genuine cost reduction.** At 0.58% per 3-session trade, break-even needs a
   round trip below ~0.6%. No retail TSE fee schedule reaches that. This is
   only possible with a market-making or institutional arrangement.
2. **A universe that is not losing to gold.** The −0.44% drag per 3 sessions is
   the larger half of the problem. A short leg, or a hedge, would address it —
   both were out of scope by the original mandate (long-only, no leverage).
3. **Order-book or real-flow data.** The current features see 5-minute bars and
   nothing else; the measured 0.58% is what is visible from that vantage point.
   Queue position, real-vs-legal flow and depth are the untested information
   sources, and they are the only ones that could plausibly move a 0.58% edge
   toward 1.5%.

Absent those, reopening this line would repeat the same measurement.

## 5. Bottom line

**The stock-selection line is closed.** The signal is real; the toll is larger;
the asset class was the wrong place to stand. Recorded here so that the next
person does not spend a week rediscovering it.

The one live question is the gold-fund premium, and it needs data that does not
yet exist in this project.
