# M6 — edge diagnosis

Dev only (1,135 sessions, 2022-2025). The 2026 holdout is spent and was used for
one audit (item 3) that cannot influence any decision. No strategy tuning, no new
models except the L3 repair that item 4 authorised.

Measurement convention: score at session t uses data through the close of t;
realised excess is close(t) → close(t+h) over gold. Execution cost is applied
separately in §1c and §5.

---

## 1. Power and break-even

### a. What the Top-1 pick actually earns (all 843 decision sessions, not only traded ones)

| horizon | mean excess vs gold | std | n | t-stat | 90% block-bootstrap CI |
|---|---|---|---|---|---|
| 3d | **+0.118%** | 6.00% | 843 | 0.38 | [−0.41%, +0.62%] |
| 5d | +0.038% | 7.72% | 839 | 0.08 | [−0.71%, +0.76%] |
| 10d | **−1.21%** | 11.58% | 841 | −1.64 | [−2.43%, −0.03%] |
| 20d | **−3.59%** | 15.54% | 828 | −3.62 | [−5.10%, −1.84%] |

The pick is flat-to-positive at 3–5 days and **significantly negative** at 10–20
days. There is no horizon where the mean is positive with any confidence.

### b. Decile spread (score → realised excess)

| horizon | D1 (worst) | D10 (best) | D10 − D1 |
|---|---|---|---|
| 3d | −1.30% | −0.18% | +1.12% |
| 5d | −1.66% | −0.22% | +1.44% |
| 10d | −2.34% | −1.51% | +0.84% |
| 20d | −5.15% | −3.52% | +1.63% |

The ranking works — D10 beats D1 by 0.8–1.6% at every horizon. But **even D10 is
negative against gold**. The model sorts stocks well within a universe that was
losing to gold; sorting is not the same as being long the right asset.

### c. Break-even per trade

Required gross = round-trip cost + two slippage legs
(slippage = 5bp + 0.25 × participation × median range; median range 2.93%).

| participation | @1.25% RT | @2.6% RT | best measured (3d) | shortfall |
|---|---|---|---|---|
| 0.10 | 1.50% | 2.85% | 0.12% | **12.5×** |
| 0.20 | 1.64% | 2.99% | 0.12% | **13.7×** |
| 0.30 | 1.79% | 3.14% | 0.12% | **14.9×** |

### d. Minimum detectable effect

| horizon | independent trades | MDE (80% power) | trades needed to resolve the observed effect |
|---|---|---|---|
| 3d | 281 | 1.00% | **20,260** |
| 5d | 168 | 1.67% | 332,586 |
| 10d | 84 | 3.54% | 724 |
| 20d | 41 | 6.77% | 147 |

At 3 days the smallest effect this sample can detect is **1.00% per trade** — the
break-even threshold — and the measured effect is 0.118%. The study is
underpowered by a factor of ~8.5, and resolving it would take ~20,000 independent
trades (≈250 years at this frequency).

---

## 2. Horizon decay (IC and Top-1 mean, holding 1–20 sessions)

| h | IC h3 | IC h10 | Top-1 mean (h3) | CI lower (h3) |
|---|---|---|---|---|
| 1 | 0.095 | 0.044 | +0.16% | −0.03% |
| 2 | 0.093 | 0.046 | **+0.27%** | −0.10% |
| 3 | 0.103 | 0.065 | +0.12% | −0.41% |
| 4 | **0.116** | 0.075 | +0.11% | −0.52% |
| 5 | 0.114 | 0.072 | +0.04% | −0.71% |
| 6 | 0.110 | 0.072 | −0.16% | −1.03% |
| 10 | 0.109 | 0.100 | −1.20% | −2.43% |
| 20 | 0.068 | 0.052 | −3.58% | −5.10% |

IC peaks at 4 days (0.116) and holds ~0.10 to day 10, but **the Top-1 mean turns
negative from day 6** and never recovers. The signal's ranking power outlives its
economic value: by the time you hold long enough to amortise cost, the excess has
already gone negative.

**No horizon has a CI lower bound above zero**, so no horizon clears cost.

---

## 3. Holdout IC audit (no decisions taken)

| | IC | rows | sessions |
|---|---|---|---|
| full 2026 | **0.266** | 1,220 | 121 |
| excluding reopening ±3 sessions | **0.245** | 1,158 | 114 |
| excluded sessions only | 0.316 | 62 | 7 |

**92% of the 0.267 survives** the reopening exclusion. The 80-day closure is not
what produced the holdout IC; the ranking genuinely held in 2026. That makes the
M5 outcome (good IC, −1.9% net) a cost/frequency problem, not a data artifact.

---

## 4. L3 audit — it was a bug

**Confirmed bug.** `m5_train.py` built L3 from `df["label"]`, which `p4.load()`
populates from `labels.parquet` — the **5-session** triple barrier — while the
purge used `h = 3` (5 sessions). So L3 trained on 5-day labels with a purge
shorter than its own label horizon: wrong target **and** label overlap into the
test block.

Fixed (rebuilt the 3-day label, purge = 5 + 2) and retrained:

| L3 version | IC | net | MaxDD |
|---|---|---|---|
| buggy | 0.075 | −23.3% | −72.8% |
| **fixed** | **0.107** | −13.6% | −51.0% |
| baseline B | 0.103 | −1.9% | −20.5% |

The IC drop to 0.075 was **the bug, not the features**. Fixed, the block is
IC-neutral (0.107 vs 0.103, well inside noise). It still loses on P&L (−13.6%),
so the feature block adds nothing and is dropped — but the earlier "features are
harmful" conclusion was wrong and is retracted.

### Separate alignment finding (matters for future intraday work)

Raw `DateTime` is a **bar start**, not a bar end: the last bar of a session is
stamped **12:25** and the pre-open bar **06:10**, while the session closes at
12:30. The BLUEPRINT contract states `ts_utc` is the bar **end** ("usable only at
or after this time"), so the pipeline is 5 minutes optimistic about bar
availability. For daily features — everything used here — this is immaterial,
because a decision is taken at the next session's open/close. It would matter for
any intraday execution or bar-level feature. **No look-ahead was introduced into
the models reported here**; the convention should still be fixed in the contract
before intraday work resumes.

---

## 5. Slippage sensitivity of the baseline

| participation | net @1.25% | net @2.6% | MaxDD |
|---|---|---|---|
| 0.10 | −1.8% | −3.5% | −20.5% |
| 0.20 | −1.9% | −3.7% | −20.5% |
| 0.30 | −2.1% | −3.9% | −20.6% |

Slippage moves the result by ±0.15 pp across a 3× range of participation. It is
**not** the binding constraint — the fee level and the weak signal are.

---

## 6. Gold-fund check — no data, stopping here

There is no gold-fund **price + NAV** pair in this project. `macro_daily.gold_fund_price`
and `gold_fund_nav` are both empty, and the only candidate,
`.cache/phase12/Ayar_etf.csv`, is not a traded price: 520 rows (2022-01-03 →
2023-12-29), values pinned between 99.80 and 100.23 with a standard deviation of
0.10 — a **synthetic 100-anchored series**, not a fund quote, and with no NAV
beside it.

Premium/discount, its autocorrelation, half-life and the spread versus the
round-trip cost therefore cannot be computed. **Item 6 stops here, as instructed.**

This matters more than it looks: it is the one structural candidate with an edge
mechanically larger than 1.5% per round trip, and it is the only one that has not
been tested.

---

## 7. Forward-test spec

`configs/frozen_rule.yaml` — frozen 2026-10-21T19:40+03:30, rule hash
`5d3016423399eee4`, predictions hash `0d5b6bfec30b19ff`.

Contents: h3 recipe (reproduce with `scripts/m3_train.py --tag h3 --h 3 --up 0.03
--dn -0.015`, seed 42, params in `reports/phase4_params.json`), walk-forward
isotonic calibration, top-90th-percentile Top-1, bi-weekly, 30% sleeve, next-open
entry, limit-up open = no fill, 1.25%/2.6% costs, kill criteria at 30 trades.

Two honest notes baked into the file:

- **The h3 model was never persisted as `.cbm`** — only its walk-forward
  predictions exist. Paper trading must retrain deterministically from the
  recipe; pointing at `catboost_A2.cbm` would silently use the 5-day model.
- **100 trades is unreachable.** At 5.3 trades/year it takes ~19 years. Stated in
  the file rather than relaxed.

---

## Verdict

### **A — an edge exists but sits below cost at every tested horizon.**

With a **C** qualifier that must not be dropped: the sample cannot resolve an
effect this small (MDE 1.00% vs measured 0.118%, needing ~20,000 independent
trades), so "below cost" is established far more firmly than "an edge exists".

The three numbers that settle it:

1. Best gross per trade at any horizon: **+0.27%** (h=2). Break-even: **1.50%**.
2. Even the top decile of the score **loses to gold** at every horizon (−0.18% at 3d).
3. Slippage is irrelevant (±0.15 pp); the gap is 12–15× the entire cost stack.

The ranking is real — IC 0.10 on dev, 0.245 on the holdout with the reopening
removed — but it sorts a universe that was losing to gold, and the per-trade
magnitude is an order of magnitude below the friction floor.

### The single next structural change

**Get the gold fund's price and NAV, and trade the premium, not the stocks.**

Rationale, from these numbers and not from taste: every stock-side lever has now
been measured and the per-trade edge is ~0.12–0.27% against a 1.5% floor — a
12× gap that no threshold, feature or horizon closes. The premium/discount on a
gold fund is a *convergence* trade: the edge is the size of the mispricing itself
(commonly 1–3% on Iranian gold funds), it does not require forecasting, and it
does not decay with the gold trend the way a long-only stock sleeve does. It is
also the one item in this diagnosis that returned "no data" rather than "no edge".

Longer holds are **not** the answer — §2 shows the Top-1 excess is negative by
day 6, so extending the horizon makes it worse, not cheaper per unit of edge.

If the fund data cannot be obtained, the honest conclusion is that this universe,
at these frictions, has no tradable edge, and the project should stop rather than
continue tuning.

---

## Files

| what | path |
|---|---|
| Power / Top-1 / decile | `reports/m6_power.csv` |
| Break-even | `reports/m6_breakeven.csv` |
| MDE | `reports/m6_power_mde.csv` |
| Horizon decay | `reports/m6_horizon_decay.csv` |
| Holdout IC audit | `reports/m6_ic_audit.csv` |
| Frozen rule | `configs/frozen_rule.yaml` |
| Scripts | `scripts/m6_analysis.py` |
