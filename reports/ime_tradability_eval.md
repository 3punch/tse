# IME gold-fund premium — tradability-filtered re-evaluation

**VERDICT: NOT CONFIRMED.**
Mean net per trade is **−1.14%** at the locked reference lag (n = 195, 95 clusters,
date-clustered t = −0.83, p = 1.00 vs random timing). **Zero of twelve cells are positive.**

**And the reason matters more than the verdict:** the apparent edge is produced entirely by
reference timing. Moving the reference one session into the future turns −1.14% into
**+1.76% with t = +2.88** — a "significant" result that is pure leakage.

**Preregistration:** `reports/ime_tradability_prereg.md`
**sha256:** `c1c68936a711a157fbfe289576fb2dd3c3960fc16abcf15713b94451abe1db9f`

---

## 0. Amendment and its reason, as required

The amendment was issued **before any performance result was computed**. The reason, recorded in the
prereg and repeated here:

> The amendment was made after inspecting only the descriptive weekday profile of price changes
> (Thu 95.2% unchanged, Fri 99.8% unchanged). No return, IC, P&L, or trade list had been produced.
> The purpose was to correct the definition of a *session*, not to select a favourable sample.

Nine locked rules are reproduced in the prereg §1. No parameter was changed after any result.

---

## 1. Inventory

| | |
|---|---|
| Source | `data/raw/tgju/ime_funds_all.parquet` — 5,778 rows, 31 funds, 2019-09-21 → 2026-10-21 |
| `ime_fund_lotus.parquet` | bit-identical subset — not used |
| Rows per fund | min 57 / median 149 / max 1,442 |
| Structural hole | **84 days**: 2026-02-26 → 2026-05-19 |
| Source truncation | 149–150 rows — TGJU truncation, not the launch date |

**Six tradability dimensions, all absent:**

| dimension | present? |
|---|---|
| `volume` | ❌ no column |
| `trade_count` | ❌ no column |
| `value` | ❌ no column |
| `status` / `halt` | ❌ no column |
| `bid` / `ask` | ❌ no column |
| `nav` | ⚠️ `gold_fund_nav` in `macro_daily.parquet`, **0.0% populated** |

`collect_ime_funds.py` requests six fields only: `open, low, high, close, date, fund`.

**Consequence:** capacity (5% of median traded value) and spread **cannot be measured**. The best
available verdict is "NOT REFUTED, pending a forward paper test with bid/ask logging". That outcome
was not reached here, so it does not arise.

---

## 2. Session definition — and what the 29% staleness actually was

Change share by weekday (149-row cohort):

| Sat | Sun | Mon | Tue | Wed | **Thu** | **Fri** |
|---|---|---|---|---|---|---|
| 0.95 | 0.91 | 0.91 | 0.95 | 0.91 | **0.05** | **0.00** |

```
Sat–Wed :  5.48% unchanged
Thu+Fri : 78.22% unchanged      (22.8% of all rows)
```

The "29% stale" figure quoted in both prior reports is **2/7 of a calendar grid**, forward-filled. It
is not an illiquidity measure, and the amendment was right to reject it.

**Calendar verification per fund (rule 5):** 28 of 29 instruments verify as Sat–Wed with no shift.
`ime_fund_rosegold_rosgold` verifies after merging. `ime_fund_lotus` is Fri–Tue and **does not**
verify after a +1 shift (Thursday stays at 0.82 against 0.05 for the cohort) — included with
`calendar_verified = False` on instruction, and reported separately below.

Sessions after the filter: **112** per 149-row fund (75%).

---

## 3. Tradable share — 79.1%, not 8.4%

After dropping Thu/Fri:

| | |
|---|---|
| fund-sessions | **4,577** |
| tradable at `t+1` | 4,317 (**94.3%**) |
| tradable over `t+1 … t+5` | **3,619 (79.1%)** |
| per-fund window share | min 64.8% · median 70.5% · max 97.7% |

**The claimed 8.4% is wrong by roughly an order of magnitude**, and the sentence built on it —
"91.6% of the signal sits on days when the fund did not trade" — describes a quantity that does not
exist in this data.

---

## 4. Reproduction of the 8.4% claim — failed

`249 of 2,947 (8.4%)` appears **only** in `gitlab_upload/docs/KEY_NUMBERS.md:116`. Searching
`scripts/`, `src/`, `reports/` and `docs/` for `249`, `2947`, `8.4`, `91.6` returns that single line
and nothing else. No script computes it.

Every plausible definition, recomputed here:

| universe | funds | rows | window | cells | clean | share |
|---|---|---|---|---|---|---|
| 29 funds (lotus out) | 28 | 207 | d..d+5 | 5,796 | 2,045 | 35.28% |
| 29 funds (lotus out) | 28 | 207 | d+1..d+5 | 5,796 | 2,454 | 42.34% |
| 30 funds (all but ayar) | 29 | 1,592 | d..d+5 | 46,168 | 42,318 | 91.66% |
| **28 funds (lotus+rosegold out)** | 28 | 150 | d..d+5 | 4,200 | 449 | **10.69%** |
| 28 funds (lotus+rosegold out) | 28 | 150 | d+1..d+5 | 4,200 | 858 | 20.43% |

**No definition produces 249 or 2,947.** The closest structure — 28 funds × 150 rows, entry plus all
five holding days clean — gives **449 of 4,200 = 10.69%**, not 8.4%.

---

## 5. A rule that turned out not to bind

| | fund-sessions with a 20-session history | passing ≥ 0.80 |
|---|---|---|
| **with** Thu/Fri | 5,640 | 2,426 (**43.0%**) |
| **without** Thu/Fri | 2,626 | **2,615 (99.6%)** |

Median change rate on Sat–Wed sessions: **0.928**; no fund is below 0.80.

**Once a session is defined correctly, the 80% rule filters 0.4%.** It is retained because it is
locked, but it is **not** doing the work — the session definition is. Reporting it as an effective
liquidity filter would be false.

---

## 6. Main table

Primary cell is fixed in the prereg: threshold 2%, PRIMARY tradability, base cost.

| variant | thresh | cost | n | mean net | 95% CI | t (clustered) | t (naive) | p vs random | clusters |
|---|---|---|---|---|---|---|---|---|---|
| **primary** | **2%** | **base** | **195** | **−1.14%** | **[−3.85%, +1.57%]** | **−0.83** | −1.94 | **1.000** | 95 |
| primary | 2% | stress | 195 | −1.91% | [−4.62%, +0.80%] | −1.38 | −3.23 | 1.000 | 95 |
| primary | 1% | base | 230 | −0.70% | [−3.17%, +1.76%] | −0.56 | −1.38 | 0.996 | 110 |
| primary | 3% | base | 155 | −0.94% | [−3.02%, +1.15%] | −0.88 | −1.30 | 0.996 | 82 |
| sensitivity | 2% | base | 193 | −0.93% | [−3.65%, +1.78%] | −0.67 | −1.56 | 0.992 | 93 |
| sensitivity | 3% | base | 154 | −0.72% | [−2.77%, +1.32%] | −0.69 | −0.99 | 0.960 | 80 |

**Cells with a positive mean net: 0 of 12.** The naive t-stat is roughly twice the clustered one —
the design effect from same-day clustering, reported as required.

---

## 7. Per-fund and halves

Per-fund means at the primary cell range from **+0.20%** (`lotuss`, n = 4) to **−4.46%** (`tabesh`,
n = 3). Only two of twenty-nine are positive, and both rest on four trades.

**`lotus` separately (calendar_verified = False):** 74 trades, mean net **−0.99%**. Its large trade
count is the only reason the panel has 195 trades at all — the 28 verified funds contribute ~121,
i.e. about four each, because 112 sessions minus a 31-session warm-up leaves 75 evaluable sessions.

**Halves:** first half −0.28% (n = 103), second half **−2.11%** (n = 92). Both negative.

---

## 8. Capacity

**Not measurable.** There is no volume, no trade count and no bid/ask anywhere in the fund data. The
preregistered 5%-of-median-traded-value rule cannot be applied. This is stated rather than
approximated, because any substitute would be invented.

---

## 9. The decisive diagnostic: the lag sweep

| reference lag | n | mean net | t |
|---|---|---|---|
| **−1** (future reference) | 196 | **+1.76%** | **+2.88** |
| 0 (same-day) | 164 | +1.21% | +1.34 |
| **+1 (locked)** | 195 | **−1.14%** | **−0.83** |

This is the signature the no-lookahead test was built to catch. At lag −1 the strategy appears
significant; at lag 0 it is positive but not significant; at the locked lag it is negative. The
result is **entirely determined by reference timing**, which means the measured quantity is not a
premium level but a one-day relative return.

Mechanically: `ratio_t = close_t / gerami_{t−lag}`. At lag 1 that ratio already contains one session
of the fund's relative move, so "the premium is low" is largely "the fund just underperformed" — a
return, not a level. The trailing median does not remove it.

**This is why `ime_fund_final.md` reported +3.49% gross: it used same-day gold (lag 0) on a panel that
included the forward-filled weekend rows.** Both choices push the number up.

---

## 10. Tests

```
24 passed in 3.01s
```

| test | what it proved |
|---|---|
| `test_no_lookahead` | premium at and before t is bit-identical when only the future changes |
| `test_scale_cancels_a_constant_factor` | the unknown grams-per-unit constant divides out |
| `test_segments_isolated_across_a_hole` | per-segment premium is 0 throughout the second segment; the whole-series version reaches 9.0 |
| `test_forced_split_at_ticker_switch` | a contiguous series is still cut at the rosegold/rosgold switch |
| `test_first_valid_premium_needs_the_scale_window` | first valid premium at index 31, as `min_periods=30` implies |
| `test_fritue_is_not_accepted_as_satwed` | **caught a real bug** — the first `verify_calendar` used mean(core) vs mean(weekend) and accepted a Fri–Tue fund unchanged |
| `test_flat_fund_is_excluded` · `test_apply_calendar_*` | session filter keeps 71% of rows and never leaks a Thu/Fri row |
| `test_change_rate_is_ex_ante` | change rate at t does not depend on t |
| `test_planted_edge_is_detected` | a real AR(1) premium in the price is found (mean net above cost) |
| `test_stale_reversion_is_not_detected_when_fills_are_required` | a premium that only "reverts" because a stale print catches up vanishes once both fill days must have traded |
| `test_shuffled_signals_give_no_edge` | shuffled signals give a negative median, near −cost |
| `test_future_reference_changes_past_premium` | lag −1 propagates future information; lag +1 does not |
| `test_date_clustered_*` | clustered SE equals iid with one trade per day, and widens under within-day correlation |

**Two real bugs were found by the tests, not by inspection:**

1. `changed()` used `close.diff().ne(0)`, which returns **True** for the first row because
   `NaN != 0` is True in pandas. Every fund's first session was silently counted as traded.
2. `verify_calendar()` compared the mean of {Sat..Wed} against the mean of {Thu,Fri}. A Fri–Tue fund
   has a quiet Thursday and a busy Friday, so those means can order correctly while the calendar is
   wrong. The block now has to be checked weekday by weekday.

---

## 11. Bugs in `scripts/ime_crosssection.py` (listed as required, not reused)

| line | bug |
|---|---|
| 30 | `COST_RT = 0.0023` while the fee arithmetic on the same line gives `0.0023475` |
| 85 | the 30-day median **includes the signal day** (`.rolling(30)` with no `.shift(1)`) — mechanical negative autocorrelation |
| 101 | "IC" is one `spearmanr` over stacked fund-days, with no per-date demeaning and no clustering |
| 104 | the stale-entry skip is applied to the IC diagnostic only, **never to the backtest** |
| 131 | the **signal day's own close-to-close return** is credited to the position — a one-session look-ahead |
| 138 | only **half** a round trip is charged, at entry; **nothing at exit** |

---

## 12. What contradicts the two prior reports

| claim | source | this study |
|---|---|---|
| "the edge is real, 15–18× cost coverage" | `ime_fund_final.md` | gross edge is a lag artefact; at the locked lag net is −1.14% |
| "29% stale days is a liquidity warning" | `ime_fund_final.md` | 5.48% on Sat–Wed; the 29% is the forward-filled weekend |
| "249 of 2,947 (8.4%) tradable" | `KEY_NUMBERS.md:116` | 79.1% tradable after a correct session definition; no definition reproduces 249 |
| "91.6% of the signal sits on days the fund did not trade" | `KEY_NUMBERS.md:125` | describes a quantity that does not exist; the row it refers to counts clean 6-day windows |
| "27 of 27 funds negative IC, median −0.391" | `KEY_NUMBERS.md:114` | not computed by any script in the repo; not verified here |
| "NOT RELIABLE" | `KEY_NUMBERS.md` | **directionally correct**, for a different reason: the problem is reference timing, not staleness |

---

## 13. Verdict

**NOT CONFIRMED.**

| criterion (prereg §6) | result |
|---|---|
| mean net per trade > 0 | ❌ −1.14% |
| date-clustered 95% CI lower bound > 0 | ❌ −3.85% |
| p < 0.05 vs random timing | ❌ 1.000 |
| ≥ 30 independent trades | ✅ 195 trades, 95 clusters |
| positive in both halves | ❌ first −0.28%, second −2.11% |

Four of five fail. The trade count passes, so this is **not** an inconclusive study — it is a
negative one.

**What would have to change for this line to be reopened:** a reference series with a measured
timestamp, so that the premium is a level rather than a one-day relative return. The repo has no such
timestamp for either the fund or the gold series; every daily file is stamped 00:00:00. Until that is
resolved, any result here is a statement about the alignment assumption, not about the funds.

---

## 14. Files created and how to reproduce

| path | role |
|---|---|
| `reports/ime_tradability_prereg.md` | preregistration, sha256 above |
| `scripts/ime_tradability/__init__.py` | package |
| `scripts/ime_tradability/premium.py` | `build_premium` (verbatim) + segment isolation |
| `scripts/ime_tradability/sessions.py` | session definition, calendar verification, reference alignment |
| `scripts/ime_tradability/tradability.py` | flags + 8.4% reproduction |
| `scripts/ime_tradability/evaluate.py` | trade construction, clustered inference, random baseline |
| `scripts/ime_tradability/run.py` | runs everything, writes the tables |
| `scripts/ime_tradability/test_premium.py` | 5 tests |
| `scripts/ime_tradability/test_sessions.py` | 7 tests |
| `scripts/ime_tradability/test_tradability.py` | 6 tests |
| `scripts/ime_tradability/test_evaluate.py` | 6 tests |
| `reports/ime_tradability_eval.md` | this report |
| `reports/ime_tradability/sessions.csv` | per-fund session counts and verification |
| `reports/ime_tradability/reproduce_claim.csv` | every definition tried for the 8.4% |
| `reports/ime_tradability/tradable_share.csv` | per-fund tradable shares |
| `reports/ime_tradability/main_table.csv` | 12 cells |
| `reports/ime_tradability/per_fund.csv` | per-fund results |
| `reports/ime_tradability/halves.csv` | first/second half |
| `reports/ime_tradability/lag_sweep.csv` | the lag diagnostic |
| `reports/ime_tradability/verdict.json` | machine-readable verdict |

**Reproduce:**

```bash
cd "C:/Users/goatt/OneDrive/Desktop/tse_project"
.venvs/tabpfn/Scripts/python.exe -m pytest scripts/ime_tradability -q
.venvs/tabpfn/Scripts/python.exe -m scripts.ime_tradability.run
```

No existing file was modified. Nothing under `data/processed/`, `models/` or `configs/` was touched.
`Ayar_etf.csv` was not used. `ime_crosssection.py` was read for its bugs and not imported.
