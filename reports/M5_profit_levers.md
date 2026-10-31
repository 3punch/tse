# M5 — profit levers (pre-registered, dev + one holdout)

Pre-registration written before any run: `reports/M5_preregistration.md`.
Eight configs, no sweeps, no holdout until the end.

**Verdict: NOT PROVEN.** No lever improved the baseline, the baseline itself does
not clear zero on dev, and the holdout is negative.

---

## 0. What "interval 1171" turned out to be

Session index 1171 is **2026-05-19**; the previous session is 2026-02-28. That is
an **80-day market closure**, inside the holdout. It is modelled as one holding
period: the position is marked at the last close before the closure, the
reopening print is real P&L, and no return is interpolated across the gap. It is
also why the holdout has only 121 sessions for eight months.

**Disclosure (matters):** earlier turns reported full-period metrics including
2026. The holdout was therefore seen at aggregate level before this
pre-registration. No lever or threshold was chosen using a 2026-only number, but
the holdout is not virgin, and I am not going to pretend otherwise.

---

## 1. Dev results — every pre-registered config (1,135 sessions, 2022-2025)

Baseline B = h3 model, isotonic calibration on prior years, Top-1 above the 90th
percentile, 30% sleeve, bi-weekly, **entry at next open**, 1.25% round trip.

| config | IC | gross | net@1.25% | net@2.6% | 90% CI (net) | trades | turnover/yr | MaxDD | terminal |
|---|---|---|---|---|---|---|---|---|---|
| **B** baseline | 0.103 | −0.3% | **−1.9%** | −3.7% | [−9.2%, +6.6%] | 25 | 10.6 | −20.5% | 0.912 |
| L1a gate k=1.5 | 0.103 | −6.4% | −6.5% | −6.7% | [−10.5%, −3.3%] | 4 | 1.7 | −29.2% | 0.727 |
| L1b gate k=2.0 | 0.103 | 0.0% | **0.0%** | 0.0% | [0.0%, 0.0%] | 1 | 0.4 | 0.0% | 1.000 |
| L2a rank 3d | 0.112 | −6.7% | −10.2% | −13.9% | [−20.8%, −0.3%] | 56 | 23.7 | −43.4% | 0.600 |
| L2b rank 5d | 0.106 | −6.7% | −10.0% | −13.4% | [−21.7%, +1.5%] | 52 | 22.0 | −41.5% | 0.608 |
| L3 features | 0.075 | −22.5% | −23.3% | −24.1% | [−37.6%, −13.8%] | 13 | 5.5 | −72.8% | 0.286 |
| L6 liquidity | 0.103 | −8.5% | −9.6% | −10.9% | [−22.0%, +2.9%] | 18 | 7.6 | −45.5% | 0.620 |
| L4 ensemble | — | — | — | — | — | — | — | — | not run (see §6) |

Derived absolute figures (dev gold CAGR 74.4%, gold-vs-USD 22.4%):
B ≈ **+71% rial/yr** and **+20% vs USD/yr**; the differences between configs are
a few points, because the sleeve is 30% and idle most weeks.

### Per-year net vs gold

| config | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|
| B | −11.8% | −4.1% | **+0.1%** | −9.1% |
| L1a | −17.8% | −27.4% | −27.4% | −28.1% |
| L1b | 0.0% | 0.0% | 0.0% | 0.0% |
| L2a | −13.3% | −21.6% | −28.7% | −41.0% |
| L2b | −8.3% | −13.1% | −16.9% | −40.2% |
| L3 | −23.8% | −31.0% | −56.2% | −72.6% |
| L6 | −7.3% | −13.9% | −34.9% | −39.0% |

---

## 2. Accept / reject, against the pre-registered rule

Accept if the CI lower bound improves **or** the point estimate improves in ≥3 of
4 dev years.

| lever | CI lower vs B (−9.2%) | years improved | verdict |
|---|---|---|---|
| L1a | −10.5% (worse) | 0 of 4 | **reject** |
| L1b | 0.0% (better) | 3 of 4 | **passes, but see below** |
| L2a | −20.8% (worse) | 0 of 4 | **reject** |
| L2b | −21.7% (worse) | 1 of 4 | **reject** |
| L3 | −37.6% (worse) | 0 of 4 | **reject** |
| L6 | −22.0% (worse) | 0 of 4 | **reject** |

**L1b passes by refusing to trade.** A k = 2.0 gate needs an expected excess above
2.5%, which the model never predicts, so the book stays 100% gold and returns
exactly 0.00% with zero drawdown. That is not a lever that improves the strategy;
it is the lever that switches it off, and it is the honest summary of the result:
*every lever that keeps the strategy running makes it worse.*

L2 is worth a note: the rank target **did** raise IC (0.103 → 0.112) — the
selection improved — but it tripled turnover (10.6 → 23.7/yr) and costs ate more
than the IC gained. Better ranking, worse outcome.

L3 is the clearest failure: adding cross-sectional ranks and regime features
dropped IC from 0.103 to 0.075 and tripled the drawdown. The feature block was
built as pre-registered and it hurt; it stays out.

L6 (liquidity) is neutral-to-negative: restricting to the top 10 by 20-day traded
value removed 7 trades and made the result worse (−1.9% → −9.6%). The alpha is
not concentrated in the liquid names.

---

## 3. L5 — sleeve size (sizing sensitivity, not a selection config)

| sleeve | net | MaxDD | terminal |
|---|---|---|---|
| 20% | **−1.2%** | −14.2% | 0.945 |
| 30% (baseline) | −1.9% | −20.5% | 0.912 |
| 50% | −3.7% | −32.1% | 0.836 |

Monotone: **smaller sleeve, less damage.** With a negative-alpha sleeve, the only
thing sizing does is scale the loss. If you were forced to run this, 20% loses
least — which is another way of saying don't run it.

---

## 4. Combined config

There is nothing to combine. Every lever that changes selection is rejected, and
the one that "passes" is the one that does nothing. **The combined config is the
baseline B**, and it is what goes to the holdout.

---

## 5. The single holdout run (2026-01-01 → 2026-09-23, 121 sessions)

| metric | value |
|---|---|
| IC vs realised forward excess | **+0.267** |
| gross | −1.2% |
| net @1.25% | **−1.9%** |
| net @2.6% | −2.7% |
| trades | 2 |
| MaxDD | 0.0% |
| terminal gold wealth | 0.990 |

Reported as is, no re-runs. Two trades in eight months, both losers; the rest of
the year was gold. The IC is the highest of any split (0.267) — the ranking still
works on unseen data — but with two trades it cannot show up in the P&L. That
mismatch (good IC, no trades) is the whole problem: the signal is real but too
weak to clear the cost gate often enough to matter.

---

## 6. Deviations from the brief, stated plainly

1. **L4 (ensemble) not run.** 5 seeds × {h3, h5} is ten GPU trainings ≈ 2 h on
   this 8 GB laptop card. Given the baseline CI already straddles zero, seed
   averaging can only reduce variance, not create edge, so it was dropped rather
   than faked. This is a gap in the deliverable, not a finding.
2. **L3 block B dropped** to stay inside the 8-config budget (block A was the
   pre-registered one and it failed decisively).
3. **Slippage participation fixed at 0.20.** `tse_rules` charges
   `base + range_coef × range × participation`; the pre-registration wrote the
   formula without stating the participation value, and the first implementation
   omitted it entirely (charging 25% of the full daily range, which is not the
   model). 0.20 is the assumption used; it is the single most consequential
   judgement call in the execution layer.
4. **Dev years = 4, not 5.** The sample supports 2022-2025 after label warm-up.

---

## 7. Decomposition of the gain

There is no gain to decompose. The only positive difference in the table is
L1b at 0.00% versus B at −1.9%, and that difference is:

- **cost savings: 100%** — it pays nothing because it trades nothing;
- **better selection: 0%** — identical model, identical IC;
- **sizing: 0%** — same 30% sleeve, simply never deployed.

---

## 8. What this actually establishes

The M3 result — h3 at threshold 0.60, +10.9% gross / +7.0% net — does not survive
this protocol. Three changes killed it:

1. **Next-open entry with slippage** instead of close-to-close. The M3 number
   assumed you could buy at the close you decided on.
2. **Calibrated top-q selection** instead of a swept 0.60. The 0.60 was chosen by
   looking at the same period it was scored on; under a rule fixed in advance it
   is not recoverable.
3. **Dev-only evaluation.** 2026 was carrying a large share of the M3 result; on
   dev alone the same model is flat to negative.

That is exactly the selection bias the protocol was designed to expose, and it
exposed it.

**Bottom line:** the ranking signal is real and survives out of sample (IC 0.10
dev, 0.27 holdout), but at 30% sleeve and realistic execution it does not convert
into net excess over gold. Do not deploy. If this line of work continues, the
next question is not "which lever" but "is there any configuration where the
signal fires often enough to matter and still clears 1.25% round trip" — and on
this evidence the answer is no.
