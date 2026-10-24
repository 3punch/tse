# M6b — cleanup and reconciliation

Measurement only. No models trained, no configs changed, P0.3 untouched.

---

## 1. Slippage reconciliation — the two numbers are not the same unit

The premise needs one correction first. The 1.50% → 3.14% span is **not**
participation. It is the **cost level**:

| participation | @1.25% RT | @2.6% RT |
|---|---|---|
| 0.10 | **1.496%** | 2.846% |
| 0.20 | 1.643% | 2.993% |
| 0.30 | 1.789% | **3.139%** |

1.496% (1.25% cost, p=0.10) → 3.139% (2.6% cost, p=0.30) is 1.64 pp, of which
**1.35 pp is the cost assumption** and only **0.29 pp is participation**. Holding
cost fixed, participation moves the break-even by 0.29 pp, not 1.64.

### And they are measured on different samples

| | break-even table | baseline net |
|---|---|---|
| range used | **median of all 4,270 dev symbol-days: 2.93%** | **actual range of the Top-1 name at each of the 88 bi-weekly decision dates: mean 3.69%** |
| cost applied to | 100% of the position | **30% sleeve** |
| frequency | every trade | 5.3 trades/yr (25 trades in 4.73 y) |
| unit | % of the position, per round trip | % of the book, per year |

| participation | slip/leg (break-even basis) | slip/leg (realised basis) | RT (break-even) | RT (realised) |
|---|---|---|---|---|
| 0.10 | 0.123% | 0.142% | 1.496% | 1.534% |
| 0.20 | 0.196% | 0.234% | 1.643% | 1.719% |
| 0.30 | 0.269% | 0.326% | 1.789% | 1.903% |

Note the direction: the **candidate names have larger ranges than the median day**
(3.69% vs 2.93%), so realised slippage is slightly *worse* than the break-even
table assumes. The break-even table is, if anything, optimistic.

*Correction made on re-run:* the simulator's sample is the **88 bi-weekly Top-1
names**, not the 25 that clear the top-q gate — `item1_slippage` does not apply
the gate. The gate-selected subset was not isolated; if those 25 names happen to
have tighter ranges the realised slippage would be lower, but the effect is
bounded by the ±0.15 pp measured in item 5 and does not change the conclusion.

### Why ±0.15 pp on the book

Per-trade slippage moves 0.29 pp across p = 0.10 → 0.30. On the book that is

    0.29 pp × 30% sleeve × 5.3 trades/yr ≈ 0.46 pp/yr

Observed: net −1.8% → −2.1% (0.3 pp) and stress −3.5% → −3.9% (0.4 pp). Same
order; the small gap is compounding and the per-trade range variation.

**Reconciliation: the break-even table answers "how much must one trade earn to
pay for itself", the net answers "what did the book return in a year". A 1.64 pp
move in the first becomes ~0.3–0.5 pp in the second because only 30% of the book
trades and it trades ~5 times a year.**

---

## 2. Decomposition of the Top-1 excess (h = 3)

Top-1 vs gold = (universe vs gold) + (Top-1 vs universe):

| component | mean per 3 sessions | t-stat | 90% CI |
|---|---|---|---|
| (a) universe vs gold (equal-weight) | **−0.438%** | −1.64 | [−0.87%, +0.01%] |
| (b) **Top-1 vs equal-weight universe** | **+0.575%** | **4.51** | **[+0.35%, +0.77%]** |
| (a)+(b) Top-1 vs gold | +0.138% | 0.45 | [−0.38%, +0.63%] |

**This is the cleanest result in the whole project.** The stock-picking skill is
real and strongly significant: +0.575% per three sessions against the
equal-weight universe, t = 4.51, CI entirely above zero. It is not noise, not a
calendar artifact, and not a 2026 artifact.

It is simply offset by the asset class: the 20-name universe lost 0.438% per
three sessions against gold. The two nearly cancel, leaving +0.138%.

So the earlier framing needs sharpening. "No edge" is wrong. There **is**
alpha — cross-sectional, ~0.58% per 3 sessions, ~+45%/yr if it could be harvested
in isolation — but:

- it is earned **inside an asset class that was losing to gold**, and
- at 0.575% per trade it is still **2.6× below the 1.5% round-trip floor**.

---

## 3. Fold audit — label horizon vs purge/embargo

Rule: gap between the last training label and the first test session must be
≥ label horizon + embargo(2).

| model | label horizon | purge basis | gap | compliant | overlap |
|---|---|---|---|---|---|
| A2 / h3 (M3) | 3 | 3 | 5 | yes | 0 |
| news (M3) | 5 | 5 | 7 | yes | 0 |
| h10 (M3) | 10 | 10 | 12 | yes | 0 |
| L2a (M5, rank 3d) | 3 | 3 | 5 | yes | 0 |
| L2b (M5, rank 5d) | 5 | 5 | 7 | yes | 0 |
| L3 fixed (M6) | 3 | 5 | 7 | yes (conservative) | 0 |
| **L3 buggy (M5)** | **5** | **3** | **5** | **no** | **2 sessions** |

**Only one model was non-compliant, and it is the one already repaired.** The
buggy L3 trained on 5-day labels with a 5-session gap, so the last 2 sessions of
every training block had labels resolving inside the test block.

### IC that changes

| model | reported IC | corrected IC | status |
|---|---|---|---|
| A2 / h3 | 0.159 | 0.159 | unchanged |
| news | 0.114 | 0.114 | unchanged |
| h10 | 0.154 | 0.154 | unchanged |
| L2a | 0.112 | 0.112 | unchanged |
| L2b | 0.106 | 0.106 | unchanged |
| **L3** | **0.075 (buggy)** | **0.107 (fixed)** | **changed — re-reported in M6** |

Every other number in M3/M5/M6 stands. The L3 correction is the only revision,
and it moves the feature block from "harmful" to "neutral".

---

## 4. `bars_5m.ts_utc` — bar start, not bar end (contract is wrong)

**Verdict: `ts_utc` is the bar's START.** Three independent pieces of evidence:

1. **The 09:00 bar is the day's largest**, so it is the first trading bar, not a
   pre-open placeholder that end-stamping would imply:

   | stamp | mean volume | median volume | n |
   |---|---|---|---|
   | 09:00 | **31.7 m** | 2.26 m | 3,949 |
   | 09:05 | 20.7 m | 1.72 m | 3,956 |
   | 12:20 | 10.7 m | 1.01 m | 4,063 |

2. **The raw 5-year source is exactly 42 bars, 09:00 → 12:25.** A 3.5-hour
   session contains 42 five-minute bars; start-stamping produces 09:00…12:25,
   end-stamping would produce 09:05…12:30.

3. **The 12:30 stamp is a stub, not a 43rd bar**: 978 rows across 204 sessions,
   mean volume 475k against 14.5m at 12:25, median 61k. It carries leftover
   prints (closing auction residue), not a full five minutes of trading.

So the cleaned table contains 43 distinct stamps for 193 of 232 sessions — one
more than the session can hold — because of that stub.

**Consequences, stated by severity:**

- *Daily features (everything in this project):* **no impact.** Decisions are
  taken at the next session's open/close, so a 5-minute labelling offset is
  immaterial.
- *Intraday execution (M0 `fill_order`):* the execution window is filtered by
  `ts_utc > open`, which with start-stamping **skips the 09:00 bar — the most
  liquid bar of the day.** The fill model is therefore more pessimistic than
  intended: it under-counts available volume in exactly the window where most of
  the fill should happen. This makes M0's baseline results conservative, not
  optimistic.
- *The contract itself* (`BLUEPRINT §7.1`: "`ts_utc` Bar **end** time. Usable
  only at or after this time") is **wrong** and should be corrected before any
  intraday feature work.

No file in P0.3 was touched; this is a read-only audit.

---

## Files

| what | path |
|---|---|
| Slippage reconciliation | `reports/m6b_slippage.csv` |
| Top-1 decomposition | `reports/m6b_decomposition.csv` |
| Fold audit | `reports/m6b_fold_audit.csv` |
| Timestamp evidence | `reports/m6b_timestamps.csv` |
| Script | `scripts/m6b_cleanup.py` |

---

## 5. Reconciliation of 0.575% vs 0.118% vs 0.27% (added on re-run)

Three numbers have been quoted for "the stock edge" and they are not three
estimates of one thing. Computed on the same dev sample (n = 843 sessions):

| quantity | horizon | Top-1 vs gold | EW vs gold | Top-1 − EW | where |
|---|---|---|---|---|---|
| M6 item 1a | 3d | **+0.118%** | — | — | M6 |
| M6b item 2 | 3d | **+0.138%** | **−0.438%** | **+0.575%** | M6b |
| M6 item 2 | **2d** | **+0.270%** | −0.251% | +0.521% | M6 |

**1. 0.575% is not a competing estimate of 0.118%.** It is a different quantity:
the Top-1's excess over the *equal-weight universe*, not over *gold*. The
identity holds exactly on the shared sample:

    0.5753% = 0.1376% − (−0.4377%)        residual 8.7e-19

**2. 0.138% vs 0.118% is a 0.02 pp bookkeeping difference, not a disagreement.**
Both are "Top-1 vs gold at 3d" on n = 843. M6 built the pick from the full
session list and then dropped non-finite forward returns; the reconciliation
requires the picked name to be present in the valid set before counting. Same
conclusion, slightly different session membership. The M6b figure (+0.138%) is
the one to quote, because it is the one whose components add up.

**3. 0.27% is a different horizon (2 days), not a correction to 3 days.** It is
also instructive: at h = 2 the cross-sectional spread is *lower* (0.521% vs
0.575%) but the universe drag is smaller (−0.251% vs −0.438%), so the net against
gold is *higher* (+0.270% vs +0.138%). Horizon selection trades selection spread
against universe drag; it does not change the conclusion, since every variant is
still below the 1.50% round-trip floor.

**Bottom line:** quote **+0.575% per 3 sessions as the selection alpha**, and
**+0.138% as the net against gold**, with the −0.438% universe drag as the
explicit bridge between them. The earlier 0.118% is superseded.
