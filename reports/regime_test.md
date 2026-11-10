# Regime-conditional allocation — verdict

**Pre-registration:** `reports/REGIME_PREREG.md`, sha256 `da672a85…`
**Run:** `python scripts/regime_test.py`
**Window:** 2022-04-18 → 2026-07-25, **959 sessions** (4.0 years)
**Verdict:** **NOT CONFIRMED** — 3 of 5 pre-registered criteria fail.

---

## 1. The result

| metric | R0 control | R1 regime | gold |
|---|---|---|---|
| terminal wealth (in gold units) | 0.1275 | **0.4970** | 1.0000 |
| CAGR vs gold | −40.27% | **−16.05%** | 0.00% |
| max drawdown | −90.8% | −52.5% | 0.0% |
| hit rate (sessions with positive excess) | 21.5% | 3.4% | — |
| switches per year | 40.8 | **6.8** | — |
| R1 90% bootstrap CI on CAGR | — | **[−29.07%, −6.37%]** | — |

Regime labels over the window: `gold_led` 528 (55.1%), `flat` 296 (30.9%),
`stock_led` 135 (14.1%). Well above the 10% floor in §8.2 of the pre-registration,
so the result is not a handful of trades.

Per calendar year, excess vs gold:

| year | R0 | R1 |
|---|---|---|
| 2022 | −41.18% | −13.63% |
| 2023 | −28.22% | −5.93% |
| 2024 | −32.06% | −3.59% |
| 2025 | −51.68% | −23.33% |
| 2026 | −8.00% | −17.26% |

Under 2.6% stress cost: R0 −65.76%, R1 −23.34%. The sign does not change.

---

## 2. Criteria

| # | criterion | threshold | actual | |
|---|---|---|---|---|
| 1 | R1 CAGR vs gold | > +3.0%/yr | **−16.05%** | FAIL |
| 2 | R1 − R0 | > +2.0%/yr | **+24.22 pp** | PASS |
| 3 | years with positive excess | ≥ 4 of 6 | **0 of 5** | FAIL |
| 4 | MaxDD in gold units | < 35% | **52.5%** | FAIL |
| 5 | switches per year | < 25 | **6.8** | PASS |

The interesting number is criterion 2. The regime filter **cut the loss by 60%**
(−40.3% → −16.1%). That looks like a real effect. It is not.

---

## 3. Why it is not a real effect

Two diagnostics, both run after the pre-registered test and reported as such.

### 3a. Remove the cost

| arm | cost 1.25% + slippage | cost 0 | trades |
|---|---|---|---|
| R0 | −40.27% | **−0.58%** | 163 |
| R1 | −16.05% | **−8.77%** | 27 |

At zero cost R0 is **flat** — the stock picks match gold gross, which is the same
finding as M6 (`+0.118%` per 3 sessions, statistically zero). And R1 at zero cost
is **worse** than R0 by 8.2 points.

So the regime filter does not select better moments. It selects **fewer** moments.
163 trades at ~1.64% all-in is ~267% of drag; 27 trades is ~44%. The entire +24 pp
"improvement" is the difference between two toll bills.

### 3b. Invert the filter

If the detector carries information, holding stocks in `gold_led` and gold in
`stock_led` must be much worse. It is not:

| arm | CAGR vs gold | switches/yr |
|---|---|---|
| R1 (pre-registered) | −16.05% | 6.8 |
| R1 inverted | **−17.25%** | 26.8 |

Within 1.2 points of each other. The direction of the label is irrelevant; only
the amount of time spent in stocks matters.

### 3c. The label points the wrong way

Top-1 stock, forward 3-session excess vs gold, grouped by the regime at the
decision session (925 observations):

| regime | n | mean excess | median | t-stat |
|---|---|---|---|---|
| `flat` | 281 | −0.48% | −0.38% | −1.68 |
| **`gold_led`** | **514** | **+0.89%** | +0.29% | **+3.03** |
| `stock_led` | 130 | −0.12% | +0.26% | −0.23 |

The only regime where the top-1 pick is significantly positive against gold is
`gold_led` — **the one the pre-registered rule excludes.** `stock_led`, the regime
it trades in, is indistinguishable from zero.

This inverts the playbook's premise. In a gold-led regime, gold is rising fast and
a stock that still beats it is genuinely strong. In a stock-led regime the whole
basket rises, gold lags, and the relative number compresses toward zero. The
playbook assumed the opposite and was never tested until now.

**And even the +0.89% is below the 1.64% break-even.** So the correct-direction
version also fails — which is what the inverted run (−17.25%) shows.

---

## 4. What this settles

The pre-registration asked whether conditioning on regime produces a higher
return. The answer is **no, not for the reason the playbook assumed**:

1. The 60/0.10 detector does label something real, but it labels it backwards for
   this purpose.
2. Neither direction clears the cost.
3. The apparent gain from filtering is cost avoidance, not alpha. Any rule that
   keeps you out of the market most of the time shows the same improvement — a
   conclusion that generalises beyond this test and should temper how every future
   "filter" result in this project is read.

This closes the last untested door listed in `reports/FINAL_NUMBER.md`. The
recommendation there — hold gold — now rests on a test rather than an assumption.

---

## 5. Disclosure

**A bug was found and fixed between the pre-registration and the first valid run.**
The first execution labelled all 959 sessions `flat` because `build_index()`
returned a *return* series and the detector applied `log()` to it, producing NaN
wherever the basket fell. The fix was to return a price **level**. The
pre-registration document was not altered after this fix; only the implementation
was corrected. The invalid run's output was discarded and is not reported.

`reports/REGIME_PREREG.md` also carries one pre-run correction to §5 (slippage is
charged, not omitted). Both changes are disclosed here rather than quietly folded in.

**Limitations, restated:**

- The index proxy is the same 20-stock universe the strategy trades. That biases
  *toward* finding a regime effect. It still did not find one that survives cost.
- The gold series is the project's existing `gold_daily.csv`. It is not re-sourced
  and not independently verified here.
- 4.0 years, one market, one numeraire. Nothing here says a regime rule cannot work
  in a market where gold is not compounding at 83%/yr. It says this rule, on this
  data, does not.

---

## 6. Files

| file | contents |
|---|---|
| `scripts/regime_test.py` | detector + both arms + verdict logic (pre-registered) |
| `scripts/regime_diagnostics.py` | the three §3 diagnostics, runnable |
| `reports/regime_test/verdict.json` | machine-readable result |
| `reports/regime_test/per_year.csv` | year-by-year excess |
| `reports/regime_test/equity_r0.csv`, `equity_r1.csv` | daily gold-relative equity |
| `reports/regime_test/regimes.csv` | full regime series with inputs |
| `reports/regime_test/trades_r1.csv` | every trade in the treatment arm |
| `reports/regime_test/diag_cost.csv` | §3a cost attribution |
| `reports/regime_test/diag_inverted.csv` | §3b inverted filter |
| `reports/regime_test/diag_by_regime.csv` | §3c forward excess by regime |
| `reports/regime_test/diag_observations.csv` | the 925 underlying observations |

Reproduce with:

```
python scripts/regime_test.py
python scripts/regime_test.py --cost 0.026
python scripts/regime_diagnostics.py
```
