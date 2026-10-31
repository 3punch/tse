# IME tradability re-evaluation — PRE-REGISTRATION

**Written before any evaluation code was run. No performance result had been computed when this file was created.**
Only descriptive data statistics (weekday staleness shares, row counts) had been inspected.

---

## 0. Amendment record and its reason

An amendment to the original brief was issued **before any performance result was computed**. The reason, recorded here as required:

> The amendment was made after inspecting only the descriptive weekday profile of price changes
> (Thu 95.2% unchanged, Fri 99.8% unchanged). No return, IC, P&L, or trade list had been produced.
> The purpose was to correct the definition of a *session*, not to select a favourable sample.

The amendment's nine rules are reproduced verbatim in §1.

---

## 1. Locked rules

| # | Rule |
|---|---|
| 1 | Thursday and Friday rows are calendar forward-fill artefacts (95% / 99.8% unchanged). **A session = a row on Saturday–Wednesday.** Thu/Fri dropped. |
| 2 | Locked parameters: **80% changed-price share over the previous 20 SESSIONS**, **h = 5 sessions**. Not changed after seeing results. |
| 3 | **`close` only.** `open` / `high` / `low` never used. |
| 4 | `ime_fund_ayar` excluded. `rosegold`/`rosgold` merged, windows not crossing the ticker switch. `lotus` and `lotuss` treated as separate instruments. |
| 5 | For each fund compute the weekday profile of price changes; if Fri–Tue, shift dates +1 day and verify Sat–Wed; else exclude. |
| 6 | Any window crossing 2026-02-26 … 2026-05-19 is rejected. |
| 7 | Premium = deviation from the trailing price / `gerami` ratio. **No NAV exists.** |
| 8 | Do not reuse `scripts/ime_crosssection.py` logic. Its bugs are listed in the report. |
| 9 | Cluster by date for t-stats. Effective independent trades may be below 30 → verdict INCONCLUSIVE. Thresholds are not loosened. |

**Additional decisions, supplied by the owner:**

- `ime_fund_lotus` is **included with the flag `calendar_verified=False`**, after a +1 day shift, and reported separately in the sensitivity table. (Its +1 shift does not cleanly verify: Thursday remains 0.82 after the shift versus 0.05 for the cohort.)
- `build_premium` is supplied verbatim by the owner (see §3) and is not modified.

---

## 2. Data

| | |
|---|---|
| Source | `data/raw/tgju/ime_funds_all.parquet` — 5,778 rows, 31 funds, 2019-09-21 → 2026-10-21 |
| `ime_fund_lotus.parquet` | bit-identical subset of the above — **not used** |
| Rows per fund | min 57 / median 149 / max 1,442 |
| Structural hole | **84 days**: 2026-02-26 → 2026-05-19 |
| Source truncation | 149–150 rows — TGJU truncation, not the launch date |

**Six tradability dimensions are absent from every IME fund file:** `volume`, `trade_count`, `value`,
`status`/`halt`, `bid`/`ask`, `nav`. Five are absent as columns; NAV exists only as `gold_fund_nav`
in `macro_daily.parquet` at **0.0% populated**.

**Consequence, stated up front:** capacity (5% of median traded value) and spread **cannot be
measured**. The best possible verdict is therefore **"NOT REFUTED, pending a forward paper test with
bid/ask logging"**. The word CONFIRMED is not available to this study under any outcome.

---

## 3. Premium definition — `build_premium`, supplied verbatim by the owner

```python
def build_premium(close: pd.Series, ref: pd.Series, ref_lag: int = 1,
                  scale_window: int = 60, min_periods: int = 30) -> pd.Series:
    ref_l = ref.shift(ref_lag)
    ratio = close / ref_l
    scale = ratio.rolling(scale_window, min_periods=min_periods).median().shift(1)
    return close / (ref_l * scale) - 1.0
```

**Reference series:** `data/raw/tgju/gerami.parquet["close"]` — 18-karat gold, rial per gram,
3,378 rows, 2013-07-22 → 2026-10-19, date-only timestamps.

**Reference lag = 1 session** (locked). `ref_lag` is also swept over {−1, 0, +1} in the
no-lookahead test only; the sweep never selects the traded lag.

**`build_premium` is called per contiguous segment**, never on the full series, so the 60-session
rolling median never spans the 84-day hole or the `rosegold`/`rosgold` ticker switch. A new segment
starts when the calendar gap between consecutive sessions exceeds **7 days** (normal Sat–Wed gaps are
1 day and 3 days), or at a forced switch date.

**Timestamp alignment, stated as an assumption not a measurement:** the fund series and every daily
reference series carry a **single time-of-day of 00:00:00**. The repo contains no record of what time
of day an IME fund close is struck. Any fund/reference alignment is therefore an assumption; the
lag sweep in §7 is the only test of it.

---

## 4. Session and tradability definitions

**Session** = a row whose weekday is Saturday, Sunday, Monday, Tuesday or Wednesday, for funds whose
weekday profile verifies as Sat–Wed.

**Weekday verification (rule 5).** For each fund, compute the share of rows with
`close_t != close_{t-1}` for each weekday. Verdict is Sat–Wed if the mean change share over
{Sat…Wed} exceeds the mean over {Thu, Fri}. If the profile is Fri–Tue, shift all dates +1 day and
re-verify; if still not Sat–Wed, the fund is excluded.

**Measured outcome of the verification (descriptive, pre-result):** 29 of 30 funds verify as Sat–Wed
without shifting. `rosegold` is anomalous (change share 1.00 on every weekday including Friday).
`lotus` is Fri–Tue and does not cleanly verify after shifting.

**PRIMARY tradability (ex-ante, no look-ahead):**
A signal at session `t` is allowed only if, over the **previous 20 sessions** (t−20 … t−1), the share
of sessions with a changed close is **≥ 0.80**. This quantity is computable at `t` from past data only.

**SENSITIVITY tradability (ex-post, stricter):**
In addition to PRIMARY, the close on each fill day (entry and exit) must differ from the previous
session's close. If the exit day fails, exit at the first later session that passes. The number of
skipped signals and delayed exits is counted and reported.

**Random-timing baseline** samples only from days that satisfy the same tradability variant being
evaluated, with the same hold length, 2,000 permutations, seed 42.

---

## 5. Trade construction

| Element | Definition |
|---|---|
| Signal | premium at session `t` ≤ **−threshold**, thresholds {1%, 2%, 3%} — three tests only |
| Entry | `close` of session `t+1` |
| Exit | `close` of session `t+1+h`, h = 5 |
| Return | gold-neutral excess = `(1 + r_fund) / (1 + r_gold) − 1` over the holding window |
| Cost | base **0.23475%** (0.116% buy + 0.11875% sell) · stress **1.0%** |
| Overlap | if a position is open in a fund, a new signal in that fund is ignored |
| Window rejection | any entry/exit window crossing the 84-day hole, the ticker switch, or the data boundary is rejected — **not forward-filled** |

Multiple-comparison accounting: 3 thresholds × 2 tradability variants × 2 cost cases = 12 reported
cells, but the **primary cell is fixed**: threshold 2%, PRIMARY tradability, base cost. All other
cells are labelled sensitivity.

---

## 6. Success criteria

**NOT REFUTED** requires all of:
1. mean net per trade > 0
2. date-clustered 95% CI lower bound > 0
3. p < 0.05 versus random timing under the same tradability constraint
4. ≥ 30 independent trades
5. positive in both halves of the sample

**NOT CONFIRMED** if any of 1–5 fails.
**INCONCLUSIVE** if the number of independent trades is below 30, regardless of the point estimate.
The verdict is never CONFIRMED (§2).

---

## 7. Tests that must pass before results are trusted

| Test | Criterion |
|---|---|
| No-lookahead | appending an extreme price at `t` must not change `premium_t`; the lag sweep {−1,0,+1} is reported, and a large jump at −1 indicates leakage |
| Segment isolation | the rolling median never spans the hole; two segments are computed independently |
| Shuffled-label null | shuffled signals give mean net near −cost and roughly uniform p-values |
| Planted edge | a synthetic fund with a known tradable mean-reverting premium is detected; a synthetic fund whose "reversion" is purely stale-price correction is **not** detected |
| Tradability reproduction | the 8.4% claim from `KEY_NUMBERS.md` is recomputed and the exact definition that produces it is stated |

---

## 8. What will not be done

- No parameter is changed after any result is seen.
- No threshold outside {1%, 2%, 3%} is tested.
- No extra analysis beyond the tables listed in the report.
- No file outside `scripts/ime_tradability/` and `reports/` is created or modified.
- `data/processed/`, `models/`, `configs/frozen_rule.yaml` are not touched.
- `Ayar_etf.csv` is excluded everywhere (synthetic: 2-year return +0.0048% while gold returned +121.76%, return correlation −0.029).

---

## 9. Known contradictions this study must adjudicate

| Quantity | `ime_fund_final.md` | `KEY_NUMBERS.md` |
|---|---|---|
| IC | −0.383 pooled / −0.413 non-stale | same, plus "27 of 27 negative, median −0.391" |
| Gross per signal | +3.49% / +4.22% | same |
| Cost coverage | 15.2× / 18.3× | same |
| Stale rate | 29% | 29.3% |
| **Tradable share** | not stated | **249 of 2,947 (8.4%)** |
| Verdict | "the edge is real, the strategy is unproven" | **"NOT RELIABLE"** |

The 8.4% figure appears **only** in `KEY_NUMBERS.md:116`; no script in the repository produces it.
My own reproduction attempt gives 215 of 2,950 = **7.3%** under the definition "entry day through
d+5 all traded". This study recomputes it and states which definition, if any, yields 249.
