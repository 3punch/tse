# Phase 17 Independent Audit Report

**Audit date:** 2026-10-13
**Scope:** Read-only evidence audit of the Phase 17 multi-asset trading engine
(`src/trading/`) against the published headline claims. No strategy logic, parameters,
or historical data were modified. No optimization was performed.

**Disclosure (pre-audit actions):** Before this audit task was issued, during routine
end-of-session verification on 2026-10-13, `audit.py` and `multi_asset_summary.py` were
executed once with the existing configuration. This regenerated
`.cache/trading/AUDIT_REPORT.json` and `.cache/trading/MULTI_ASSET_SUMMARY.json` with
**numerically identical content** (only `audit_date`/`date`/`runtime_s` timestamps
changed). All other artifacts were inspected read-only. All independent recomputations
were performed by a scratch script in the OS temp directory
(`%TEMP%\audit_p17_recompute.py`) that writes nothing into the project tree.

---

## 1. Executive verdict

The Phase 17 headline numbers are **numerically real and exactly reproducible** from the
existing code and data: rotation +438.6% (Sharpe 1.903, MaxDD 22.64%), momentum
+407.57%, gold buy-and-hold +1067.18%, TSE equal-weight −70.85%, extreme-stress
rotation +399.78%, and the 2024–25 sub-period +229.03% (Sharpe 2.577) all recompute to
the cent from the stored equity curves and from fresh code runs. Transaction-cost
assumptions are conservative on the critical dimension: the flat overnight-gap penalty
of 0.4%/trade far exceeds the measured mean overnight gap of ≈ −0.002%/day for the
equal-weight basket, and the extreme-stress result is robust across 20 alternative
freeze seeds (395.5%–418.3%).

However, the audit **cannot validate the results as out-of-sample evidence**:

* The momentum/rotation parameters (`MOM_LOOKBACK=120`, `REBALANCE_DAYS=40`,
  `MOM_TOP_BIAS=0.10`) were selected by `sweep.py` **over 2022–2025 — the entire
  claimed test period** (sweep.py:70-79; config.py:108-110). The choice of the rotation
  strategy itself over the momentum/blend alternatives was also made by comparing them
  on 2022–2025. The "pure out-of-sample 2024–2025" claim in `audit.py` step 3b is
  therefore **circular** and is refuted by the project's own sweep script.
* The claimed "execution at open T+1" does not exist in code: the engine applies the
  execution day's **close-to-close** return and charges a flat gap penalty
  (main.py:155-158, rotation_backtest.py:136-139). Measured on TSE data this
  approximation is conservative, but it is not the advertised convention.
* The rotation-over-momentum improvement (+31.0pp over 4 years) is **not statistically
  significant** (paired daily spread t = 1.01, p ≈ 0.31).
* The portfolio is effectively a **gold + USD portfolio with ~1% average TSE weight**
  (mean weights: TSE 1.0%, GOLD 45.3%, USD 35.3%, CASH 18.4%); the headline return is
  dominated by the gold trend and the "multi-asset rotation" framing overstates the
  role of equity switching.

The reported performance is **promising and honestly computed under conservative
frictions, but not verified as unbiased out-of-sample alpha**. The dominant risk is
selection bias (parameter sweep and strategy selection on the test window), not
arithmetic error or classic same-bar look-ahead.

---

## 2. Claims verified versus claims unverified

### Verified (independently reproduced by this audit)

| Claim | Evidence |
|---|---|
| Rotation +438.6%, Sharpe 1.903, MaxDD 22.64% | Recomputed from `.cache/trading/equity_rotation.csv` (945 points, 2022-01-01..2025-12-31, 0 duplicate dates); matches `report_rotation.json`, `MULTI_ASSET_SUMMARY.json`, `EXTREME_STRESS.json.rotation_baseline` to reported precision; fresh `multi_asset_summary.py` run reproduced identical values. |
| Momentum +407.6% (407.57%) | Reproduced by live `audit.py` run (delay1_open: cum 407.57, Sharpe 1.870) and `multi_asset_summary.py`. Caveat: stale on-disk `equity_momentum.csv` shows 416.74% from an earlier engine version (§3). |
| Gold buy-and-hold +1067% (1067.18%) | Recomputed on the strategy's exact 945-day index from `data_engine.load_all()`; matches. |
| TSE benchmark −70.8% (−70.85%) | Same-index recomputation; matches. |
| USD buy-and-hold +353.77% | Same-index recomputation; matches `MULTI_ASSET_SUMMARY.json.buy_hold.usd`. |
| Rotation ×2 costs + freeze: +399.8% (399.78%) | `EXTREME_STRESS.json` + live re-derivation; robust across 20 freeze seeds: min 395.5, median 403.3, max 418.3 (published seed-42 value 399.8 near lower median — not cherry-picked upward). |
| OOS 2024–2025: +229%, Sharpe 2.58 (229.03%, 2.577) | Recomputed exactly via `run_momentum_only(data,[2024,2025], rebalance=40, use_risk=True, execution_delay=1)`. **The number is real; the "out-of-sample" designation is refuted (§6).** |
| test_trading.py 14/14 passed | Re-run: 14 passed, exit 0. |
| audit.py PASS | Re-run: exit 0, PASS, identical figures. |
| "678 of 906 days Risk-Off" (README) | Verified: 678 test-window days below the 200-day MA; 906 = 945 − 39 MA-warmup NaN days. |

### Unverified / not established

| Claim or aspect | Status | Why |
|---|---|---|
| "Pure out-of-sample" 2024–25 | **Refuted as OOS** (number verified) | Parameters selected on 2022–2025 by `sweep.py`; strategy choice also made on 2022–2025 (§6). |
| Execution "at open T+1" | **Mischaracterized** | No Open price used in the execution path (grep: "open" appears only in docstrings); flat proxy gap charged instead (§7). |
| Corporate-action-clean prices | Unverified | `fetch_real_legs.py:40-42` prefers unadjusted `close` over `adj_close`; stock dataset adjustment status not auditable locally (§4). |
| No survivorship bias in TSE universe | Unverified (documented assumption) | 20 currently-listed symbols; no delisted list available (DESIGN.md:68 admits survivorship). |
| Dividends/reinvestment | Not modeled | TSE benchmark is a price-only equal-weight index (data_engine.py:33-39); benchmark understated by unknown amount. |
| Gold/USD investable at backtest scale | Unverified | Free-market USD rate and gold ETF close are price references; no liquidity/queue evidence (§7). |
| Annualization/Sharpe conventions | Inconsistent (252 vs ≈230 TSE sessions/yr) | Rotation ann. 56.7% under 252 vs 50.7% under 230 (§3). |

---

## 3. Reproducibility results

**Commands executed (this audit), all from `src/trading/` with `PYTHONIOENCODING=utf-8`:**

| Command | Exit | Result |
|---|---|---|
| `python -m pytest test_trading.py -q` | 0 | 14 passed in 5.47s |
| `python audit.py` (pre-audit, see disclosure) | 0 | PASS; delay0 416.31% / delay1 407.57%; ×1.5 cost 403.24%; OOS-2025 +97.53%, Sharpe 2.613; 2024–25 +229.03%, Sharpe 2.577 |
| `python multi_asset_summary.py` (pre-audit) | 0 | Rotation 438.60/1.903/22.64; momentum 407.57/1.870/22.64; gold 1067.18; TSE −70.85; USD 353.77 |
| `%TEMP%\audit_p17_recompute.py` (read-only audit script) | 0 | All figures in this report |

Note: running these scripts from a legacy (cp1252) PowerShell console requires
`PYTHONIOENCODING=utf-8` because of Persian print statements (audit.py crashes with
`UnicodeEncodeError` otherwise — a tooling issue, not a logic bug).

**Metric formulas (backtester.py:29-45, `perf_stats`):**

* Cumulative return: `eq[-1]/eq[0] − 1` — **compounded**, not arithmetic sum. Equity is
  compounded daily: `new_eq = eq[-1]·(1 + gross − day_cost − gap)`
  (main.py:158; rotation_backtest.py:139).
* Annualization: `yrs = n_points/252`; `ann = (eq[-1]/eq[0])^(1/yrs) − 1`.
  **Convention issue:** TSE has ≈230 sessions/yr; using 252 inflates annualized
  figures (rotation: 56.68% @252 vs 50.65% @230) and √252 inflates Sharpe by ≈4.5%
  (1.903 → ≈1.82 under √230). Applied consistently to all columns, so comparisons are
  internally fair; absolute levels are optimistic.
* Max drawdown: `max((cummax(eq) − eq)/cummax(eq))`; equity initialized at 1.0 at
  `test_idx[0]` (main.py:124-125; rotation_backtest.py:107-108) — properly
  initialized; no pre-window drawdown included (rotation warms up `peak` for the
  DD-guard from pre-window TSE returns only, rotation_backtest.py:63-71).
* Sharpe: `mean(daily)/std(daily)·√252` on equity-curve daily returns (net of modeled
  costs); **no risk-free rate** is subtracted. Consistent across all reported series,
  but absolute Sharpe is not an excess-return Sharpe.
* Missing data: price matrix has zero NaNs after alignment (verified); missing gold/USD
  days are forward-filled ≤5 days (causal); within the test window only 1 (gold) and 29
  (USD) stale days occur — no material effect.

**Artifact inconsistency found (reproducibility gap, low severity):**
`.cache/trading/equity_momentum.csv` and `report_momentum.json` (written 2026-10-12
20:50) contain cum **416.74%** over 946 points with one duplicate date — produced by an
**earlier version** of `run_momentum_only`; they do not correspond to the current-code
headline 407.57% (945 points). Rotation artifacts (22:50) match current code. The
+407.57% claim is reproducible from current code via `audit.py`,
`multi_asset_summary.py`, or `main.py --mode momentum`, but NOT from the stale CSV.

**Currency/units:** All series are nominal IRR (gold ETF in rial; USD/rial). No FX
conversion needed or performed; units consistent. No inflation adjustment anywhere
(not claimed).

---

## 4. Data provenance and quality

| Asset | Source (from code) | Range (verified) | Notes |
|---|---|---|---|
| TSE proxy | Equal-weight average of 20 stock closes from `.cache/phase8/dataset_1d.parquet` (data_engine.py:29-41), itself built from 5-minute candles (`final_5min/`, per src/data_processing/phase8_dataset.py docstring: 2021-03-27..2026-09-23) | Parquet: 2021-05-02..2026-09-22, 21,072 rows, 20 symbols, 0 duplicate (date,symbol) rows | Price-only index: **no dividends**, no corporate-action metadata in the parquet; ffill(limit=5) + >=70% coverage filter; 20 currently-listed symbols -> survivorship risk (unverifiable locally). |
| Gold | TSE gold ETF daily close via `pytse_client.Ticker.history` (src/models/fetch_real_legs.py:26-62) -> `.cache/phase12/gold_real.csv` | 2018-06-09..2026-10-04, 1,954 rows | **`close` preferred over `adj_close`** (fetch_real_legs.py:40-42) -> corporate-action distortion possible; unverifiable locally. Early segment (2018+) contains flat 10000.0 values — data-quality issue outside the test window; inside the test window only 1 zero-move day. |
| USD | Free-market USD/IRR "sell" rate from `SamadiPour/rial-exchange-rates-archive` (bonbast snapshot), x10 Toman->Rial (fetch_real_legs.py:65-95) -> `.cache/phase12/usd_real.csv` | 2021-01-01..2026-10-04, 2,103 rows (1,199 unique closes) | Daily snapshots incl. weekends; 29 stale days in the test window after TSE-calendar alignment (ffill <=5). Not a directly investable instrument. |
| Gold ETF fallback (final_stress) | `.cache/phase12/Ayar_etf.csv` | 2022-01-03..2023-12-29 only | Coverage check (final_stress.py:48-57) correctly rejects it and falls back to gold_real.csv — verified. |

Alignment: TSE calendar is authoritative; gold/USD reindexed and ffilled <=5 days,
then `bfill(limit=2)` (data_engine.py:69-70). **Measured impact of the bfill inside the
test window: 0 rows for both gold and USD** — the theoretical look-ahead from bfill
never triggers in 2022–2025. Final matrix: 1,201 sessions 2021-05-02..2026-09-15,
zero NaNs.

Missing evidence: no data hashes are stored with the artifacts; no record of when the
parquet/CSVs were fetched; the upstream 5-minute candle store's own provenance and
adjustment conventions were not re-audited here (out of scope, but they propagate
directly into every headline number).

---

## 5. Look-ahead and leakage findings

Signal-to-execution trace: `data_engine.load_all()` →
`momentum_weights(hist through T−1)` (allocator.py:51-85) →
`rotator.rotation_weights(px through T, dt=T)` (rotator.py:94-124) → target weight
stored for day T (main.py:96-101; rotation_backtest.py:76-85) → executed on day T+1
using T+1's close-to-close return (main.py:131-158; rotation_backtest.py:114-139).

| # | Finding | File:lines | Bias | Severity | Status |
|---|---|---|---|---|---|
| L1 | **Test-period parameter selection** — momentum lookback/rebalance/top-bias grid-searched over 2022–2025; winners written into config ("won the sweep"); the strategy identity (rotation vs momentum vs blend) was also chosen by comparing variants on 2022–2025 | sweep.py:70-79; config.py:106-110 | Severe selection bias inflating every 2022–25 headline | **HIGH** | Verified (code) |
| L2 | **Circular "pure OOS" proof** — audit step 3b asserts 2024–25 played no role in parameter selection, but sweep.py ran with `years=[2022,2023,2024,2025]` | audit.py:110-132 vs sweep.py:72 | False OOS certification; `AUDIT_REPORT.json` returns PASS despite this | **HIGH** | Verified (code) |
| L3 | Close-to-close execution with flat gap penalty instead of true open-T+1 fills (details in §7) | main.py:155-158; rotation_backtest.py:136-139; config.py:65-70 | Overnight-gap capture retained; mitigated because the 0.4%/trade penalty **exceeds** the measured mean EW overnight gap (−0.002%/day) | MEDIUM (direction benign, magnitude conservative) | Verified (code + measurement) |
| L4 | First test day uses `hist = rets.loc[:dt]` (includes day-0 return) for the initial rebalance signal | main.py:97; rotation_backtest.py:77; backtester.py:113 | Day-1 signal includes day-0 close; executed day 2 → no same-day close-to-trade leak | LOW | Verified (code) |
| L5 | `bfill(limit=2)` can copy a future gold/USD price backward up to 2 days | data_engine.py:69-70 | Theoretical look-ahead | LOW (0 occurrences in test window, measured) | Verified by measurement |
| L6 | RL observation normalization uses full-sample mean/std **including test years** (computed over all rows before the train mask is applied) | rl_agent.py:81-89 | Distributional leak if RL enabled | MEDIUM for future RL runs; **absent from headline** (use_rl=False; rotation never uses RL) | Verified (code) |
| L7 | ML walk-forward trains strictly `< year start`, per-year refit; features trailing only; no global scaling | ml_models.py:92-109; data_engine.py:97-151 | None detected; ML not used in headline (use_ml=False default) | NOT DETECTED | Verified (code) |
| L8 | Phase-1 guard equity (`running_eq`, `peak`) computed with immediate undelayed execution, inconsistent with delayed executed equity in phase 2 | rotation_backtest.py:76-90 vs 114-142 | DD-guard triggers slightly off vs realized equity; small, non-systematic | LOW | Verified (code) |
| L9 | No price-limit/queue/halt modeling; `PRICE_LIMIT` and `TSE_ROUND_TRIP` defined but never referenced in any execution path (grep-verified) | config.py:84-86 | Assumes next-close fills always available | MEDIUM (see §7) | Verified (grep) |
| L10 | Benchmark uses only currently-listed 20 stocks (survivorship) and excludes dividends | data_engine.py:29-41; DESIGN.md:68 | TSE benchmark pessimistically biased; favors strategy comparison | MEDIUM (favors strategy) | Verified as documented assumption; magnitude unknowable locally |
| L11 | Timezone/session alignment: single exchange, daily bars, no cross-tz conversion; USD/gold staleness bounded (ffill ≤5) | data_engine.py:60-91 | None detected | NOT DETECTED | Verified |
| L12 | Phase-8's TRAIN/VALID/TEST split (phase8_dataset.py:9-14) is not used by Phase 17 at all; 2022–2025 is simultaneously test, sweep-validation and model-selection window | phase8_dataset.py vs sweep.py:72 | Test window never untouched | **HIGH** (same root as L1) | Verified |

The delay-0 vs delay-1 regression test (test_trading.py:111-140) proves only that the
engine applies a one-day shift; it cannot detect L1/L2/L3/L6/L9. This audit does not
treat it as sufficient evidence of no look-ahead.

---

## 6. Walk-forward and test-set integrity

**How the +229% "OOS 2024–2025" was constructed (exact mechanics):**

1. Parameters fixed at config defaults: `REBALANCE_DAYS=40`, `MOM_LOOKBACK=120`,
   `MOM_TOP_BIAS=0.10`, `VOL_TARGET=0.30`, `MAX_DRAWDOWN_GUARD=0.20`,
   `CASH_BUFFER=0.05`, `EXECUTION_DELAY=1` (config.py:62,108-115).
2. `run_momentum_only(data, [2024,2025], ...)` (audit.py:122-129) re-initializes the
   equity curve at 2024-01-01 and re-runs the same deterministic algorithm on the
   2024–2025 sub-window. The momentum signal itself uses trailing 120-day data from
   2023 (causal), so within-run signal construction is clean.
3. Result: cum +229.03%, Sharpe 2.577, MaxDD 21.09% over 466 days — reproduced exactly
   by this audit.

**Validity assessment:**

* **Training/validation/test ranges:** No model training exists in the momentum /
  rotation headline (ML/RL disabled). The de-facto "training" is the parameter sweep
  over 2022–2025 (sweep.py:72) plus informal strategy-selection comparisons in the
  docs (EXECUTIVE_SUMMARY.md §6 compares rotation/momentum/B&H on 2022–2025 and picks
  rotation). The 2024–25 interval **was** used for parameter and strategy selection.
* **Were thresholds frozen before the test interval?** No evidence of freezing.
  config.py:108-110 records that the parameters are the sweep winners, and the sweep
  covered the test interval. audit.py:113-115 acknowledges this in a docstring, then
  contradicts itself ("2024–25 had no role in optimization") — refuted by sweep.py:72.
* **One fixed strategy or an aggregate of many runs?** The published number is one
  deterministic run of one fixed configuration — but that configuration is the winner
  of a 48-combination grid (4 lookbacks × 4 rebalances × 3 biases), plus an uncounted
  number of earlier experiments visible in the artifact set (regime / blend /
  blend_norl / ml / momentum / rotation reports all exist under `.cache/trading/`),
  several inspected during development on the same window.
* **Sharpe frequency:** daily equity-curve returns annualized with √252
  (backtester.py:37); no risk-free rate.
* **Same period repeatedly inspected?** Yes — the Phase 17 iteration
  (2026-10-10..12) was driven by repeated inspection of 2022–2025 results (artifact
  timestamps show 6+ strategy variants evaluated on the same window).

**Conclusion:** The artifacts do **not** establish that 2024–25 was ever untouched.
The +229% figure is a valid sub-period statistic of a test-contaminated strategy, not
out-of-sample evidence. Genuine OOS requires either (a) parameters re-selected on
≤2023 only, evaluated once on 2024–25, or (b) forward performance on data not yet seen
(2026+).

---

## 7. Execution and transaction costs

**What the simulator models** (main.py:131-158; rotation_backtest.py:114-139;
config.py:42-79):

* Per-side fees + slippage per asset: TSE 0.438%+0.30%, gold 0.15%+0.20%,
  USD 0.10%+0.15% (config.py:42-53), charged on each per-asset target-weight change
  >2pp on execution days (one-way per change; round trips accrue over time).
* Overnight gap penalty per traded day: TSE 0.40%, gold 0.20%, USD 0.15%, applied to
  the **entire** non-cash weight rather than just the traded fraction — conservative
  (main.py:151-153).
* Cost multiplier for stress (×1.5 in audit.py; ×2.0 in final_stress.py).
* Liquidity freeze: each rebalance event is independently delayed by an extra
  `FREEZE_EXTRA_DELAY=2` days with probability `FREEZE_PROB=0.20`, drawn from
  `np.random.default_rng(42)` (main.py:91,112; rotation_backtest.py:54,98). The fixed
  seed makes the "random" freeze deterministic and reproducible. Measured across 20
  alternative seeds, extreme rotation ranges 395.5%–418.3% (median 403.3): the
  published seed-42 value (399.8%) is not a favorable draw.
* Execution delay: signals from close T are applied from day T+1 onward
  (`exec_map` mechanics, main.py:107-120).

**What it does NOT model (each verified against code):**

* **True open-price execution.** The word "open" appears only in docstrings; the engine
  credits the portfolio with the execution day's full close-to-close return
  (`r_day = rets.loc[exec_dt]`, main.py:155). A genuine open-T+1 fill would earn only
  open→close of T+1 and forfeit the overnight gap; the flat 0.4% gap penalty is the
  substitute. Measured on the equal-weight basket over 2022–25: mean overnight gap =
  −0.0018%/day (median 0.00%; only 1.6% of days below −0.5%). The penalty therefore
  **over-charges** relative to the average gap — bias direction is conservative.
  Caveat: conditional gaps on signal days and gold/USD gaps (close-only series) are not
  separately measurable from local data.
* **Separate buy/sell fees and sell-side taxes.** A single symmetric per-side fee is
  used; acceptable approximation for Iranian retail equity fees, but not explicit.
* **Bid-ask spread, market impact, partial fills, order queues.** None. `PRICE_LIMIT`
  (±5%, config.py:84) and `TSE_ROUND_TRIP` are defined but referenced nowhere:
  limit-locked days, halts, and zero-liquidity queues are not simulated. The freeze
  scenario is the only illiquidity proxy.
* **Gold-ETF vs free-market-USD microstructure.** Both handled by the same close-based
  engine; the gold ETF trades on TSE with its own limit rules — not distinguished.
* **Cash interest.** CASH earns 0% nominal (conservative; config.py:30).
* **Turnover realism.** Costs are charged only when a per-asset target weight changes
  >2pp; intra-rebalance vol-scaling changes are free (main.py:142-150) — mildly
  optimistic. Measured: 130–131 charged days; mean |Δw| 0.23–0.25 on those days.

**Stress-test interpretation:** the ×2-cost + 20%-freeze scenario multiplies an
already-conservative but structurally incomplete cost model (no limits/queues/impact).
It supports "robust to parameterized frictions", **not** "profitable under realistic
market microstructure". The gap penalty plus freeze plausibly bracket TSE conditions,
but that remains an assumption, not evidence.

---

## 8. Portfolio and rotation logic

**Ranking/selection.** Assets (TSE/GOLD/USD) are ranked by trend quality =
120-day cumulative return ÷ annualized 120-day vol (allocator.py:51-67); weights are
proportional to (score − min score + 0.10) (allocator.py:83-85), normalized with 5%
cash buffer and 70% per-asset cap (allocator.py:88-134). If no score is positive,
allocation falls to 60% gold / 20% USD / 20% cash (allocator.py:80-82). All inputs are
trailing returns through T−1 (main.py:97; rotation_backtest.py:77) — contemporaneous
information is used only for the MA200 regime flag at close T (rotator.py:40-44), and
execution is deferred to T+1, so the rotation decision itself is causal.

**Rotation overlay.** Risk-Off (DD-guard triggered, or MA200 down when ML is off)
moves 100% of the TSE weight to gold without touching cash
(rotator.py:74-91,126-131). Measured allocation over 2022–25 (from
`weights_rotation.csv`): mean TSE 1.0%, GOLD 45.3%, USD 35.3%, CASH 18.4%; max single
weight 0.712; min cash 0.05 (buffer always honored). The strategy is therefore
predominantly a gold/USD portfolio; the TSE leg contributes ≈nothing over the window
(the equal-weight index lost 70.8%). The honest framing is "gold-trend portfolio with
crash-avoidance", not a balanced three-asset rotation.

**Structural issues found:**

* **Cap breach in the Risk-Off path.** `risk_off_weights` adds the switched TSE weight
  to gold **after** `normalize_weights` has applied the 70% cap, and never re-caps
  (rotator.py:86-91). Observed maximum gold weight in the saved weights file: 0.712 >
  0.70. Small magnitude, but the documented hard limit is not enforced on every path.
* **Cash/risk limits in all paths.** `normalize_weights` is applied to base weights
  everywhere (allocator.py:88-134); the risk overlay only scales non-cash weights down
  and moves the difference to cash (risk.py:58-68) — no leverage is possible; weights
  are non-negative and sum to 1 (verified: max sum of gross exposure ≤ 1; no shorting
  anywhere in code).
* **Switching costs.** The TSE→gold switch incurs the standard per-asset fee+slippage
  on the weight change plus the gap penalty, exactly like any other rebalance
  (main.py:143-153) — correct.
* **Same universe/dates/capital for rotation and momentum.** Both run on the same
  `test_idx`, same price matrix, same cost model, same 1.0 initial equity
  (main.py:90/124; rotation_backtest.py:53/107) — comparable.
* **Disproportionate influence.** Gold dominates (45% average weight, +1067% raw over
  the window). Single-asset concentration risk is real: the strategy's fate is mostly
  the gold price path.
* **Missing/stale prices cannot help the curve.** ffill ≤5 days holds the last known
  price (zero return), never a better one; measured staleness 1 (gold) / 29 (USD)
  days. bfill never triggered in-window.
* **Contribution to return (approximate, from mean weights × asset returns):** gold
  ≈ +480pp, USD ≈ +125pp, cash ≈ 0, TSE ≈ 0, minus ~5% total costs and risk-overlay
  drag — consistent with the reported +438.6%; no single-day artifact dominates
  (best 5 days = +37.8pp of +438.6; ex-best-day = +382.9%).

---

## 9. Comparable benchmarks, including USD

All rows computed by this audit on the **identical** strategy index
(2022-01-01 → 2025-12-31, 945 points / 944 daily returns), initial capital
1,000,000,000 IRR, compounded daily, from the same price matrix the strategy uses.

| Series | Cum % | CAGR % (252) | CAGR % (230) | MaxDD % | Sharpe (√252) | Vol ann % | Final value (per 1e9 IRR) | Costs included | Dividends |
|---|---|---|---|---|---|---|---|---|---|
| **Rotation (baseline)** | +438.60 | 56.68 | 50.65 | 22.64 | 1.903 | 25.31 | 5.386e9 | Yes (~5.03% total charged) | n/a (fund/price series) |
| **Momentum (current code, rebalance 40)** | +407.57 | 54.22 | 48.32 | 22.64 | 1.870 | ~24.8 | ~5.076e9 | Yes (~5.35%) | n/a |
| Gold buy-and-hold | +1067.18 | 92.56 | 81.86 | 33.16 | 1.907 | 38.26 | 11.672e9 | No (0; one ~0.30% RT only in stress table TOTAL) | Embedded in ETF price if series is adjusted |
| USD buy-and-hold | +353.77 | 49.68 | 44.50 | 25.00 | 1.656 | 26.53 | 4.538e9 | No | n/a |
| TSE equal-weight (20 stocks) | −70.85 | −28.01 | −25.92 | 74.94 | −0.013 | 82.22 | 0.292e9 | No | **Excluded (price-only index)** |

Notes:

* The USD series exists in the same artifacts (`MULTI_ASSET_SUMMARY.json` →
  `buy_hold.usd`) and is reproduced here; it was **not** omitted from reporting — it is
  simply not investable as a passive position through a listed instrument, and the
  strategy itself holds "USD" only as a price exposure, not a bank deposit.
* Comparability caveats: (a) strategy is net of modeled costs, benchmarks are gross
  (asymmetry favors benchmarks — conservative for the strategy); (b) TSE benchmark
  excludes dividends and includes survivorship (both favor the strategy's relative
  showing); (c) gold benchmark may include unadjusted corporate actions (§4); (d) all
  series share identical start/end timestamps, so no range-mixing occurs.
* Fair summary: on a matched basis the rotation strategy's risk profile (MaxDD 22.6%,
  vol 25.3%) is materially better than gold (33.2%, 38.3%) at roughly half gold's
  return, and crushes the TSE index; gold wins on absolute return. The claims as
  published are consistent with these measurements.

---

## 10. Statistical reliability

Computed by this audit from the rotation equity curve (944 daily net returns):

* **Independent observations:** ≈944 daily returns; with mild autocorrelation
  (Newey-West L=5 SE / iid SE = 1.04), effective independent sample ≈ 900. Daily bars
  are the correct unit — no intraday pseudo-replication anywhere.
* **Significance of absolute performance:** naive t-stat on mean daily return = 3.68;
  NW-adjusted 95% CI for the daily mean = [0.00086, 0.00297] → annualized return CI
  ≈ [24%, 111%] (252 factor). Block bootstrap (20-day blocks, 2,000 reps): cumulative
  return 2.5/50/97.5 percentiles = **+121% / +460% / +1335%**, P(cum < 0) = 0.000.
  The strategy's absolute profitability over this window is statistically solid under
  resampling.
* **Concentration:** best 5 days contribute +37.8pp of +438.6pp (8.6%); excluding the
  single best day leaves +382.9%. Yearly returns 34.8 / 16.2 / 68.0 / 101.5 — positive
  in all four years, no single year dominates. Not an outlier-driven artifact.
* **Rotation vs momentum (the claimed rotation edge):** paired daily spread
  mean = +0.49bp/day, **t = 1.01 (p ≈ 0.31)**, rotation better on only 46.7% of days.
  The +31pp headline difference over four years is **within noise**; the claim
  "rotation beats momentum" is directionally consistent across 3 of 4 years but not
  statistically established.
* **Turnover:** 130–131 cost-charged days over 944 (~14%); mean |Δw| on those days
  0.23–0.25 — moderate; holding periods ~40 sessions. Cost drag 5.0–5.4% total over
  four years is small relative to returns.
* **Serial correlation:** NW ratio 1.04 → autocorrelation is minor; naive Sharpe is
  only mildly misleading here (would be a larger issue for monthly or illiquid
  series).
* **Multiple testing / selection bias (dominant threat):** ≥6 strategy variants
  (regime, blend, blend_norl, ml, momentum, rotation), a 48-cell parameter grid
  selected by Sharpe on the full window, and qualitative strategy selection on the
  same window. None of the resampling above accounts for this; a rough
  Bonferroni-style intuition (≈300 effective comparisons incl. the grid and variants)
  implies the selection-adjusted significance of the momentum/rotation edge is far
  weaker than the raw t-stats. This cannot be quantified exactly without a complete
  experiment ledger (not maintained).

**Verdict for §10:** profitability of the *tested configuration on this window* is
statistically robust; the *generalizable edge* (especially "rotation > momentum") is
not established, and selection bias is unquantified but material.

---

## 11. Existing test coverage and gaps

All 14 tests re-run and passing. What each proves / does not prove:

| Test | Proves | Does not prove |
|---|---|---|
| test_normalize_sums_to_one_and_nonneg | Weights sum to 1, non-negative, all assets present | Nothing about returns or timing |
| test_normalize_enforces_cash_buffer | ≥5% cash after normalization | Buffer after the Risk-Off switch (post-hoc path) — not covered (see §8 cap/buffer breach) |
| test_normalize_caps_single_asset | 70% cap inside normalize | Cap after `risk_off_weights` — **not covered** (0.712 breach exists) |
| test_risk_reduces_exposure_in_deep_drawdown | DD-guard scales exposure | Correctness of DD state under delayed execution (L8) |
| test_risk_vol_target_scales_down_when_vol_high | Vol-targeting reacts to high vol | Calibration of the 30% target |
| test_combine_weights_keeps_all_assets | Blend keeps all assets, sums to 1 | Blend profitability; blend lacks gap penalty (not covered) |
| test_perf_stats_basic | perf_stats arithmetic on a toy curve | Annualization convention (252 vs 230) |
| test_momentum_scores_rank_positive_trend_higher | Ranking direction on synthetic trends | Signal efficacy on real data |
| test_execution_delay_zero_vs_one_differ | delay=0 ≠ delay=1 (shift exists) | That delay=1 equals honest open-T+1 fills (it does not, §7) |
| test_config_defaults_are_audit_safe | Defaults delay=1, multiplier=1, rebalance≥20 | Any anti-look-ahead property |
| test_liquidity_freeze_reduces_return | Freeze param reduces/keeps return on synthetic data | Realistic freeze probability/severity |
| test_rotator_risk_off_switches_tse_to_gold | Risk-Off moves TSE→gold, cash fixed, sums to 1 | Cap preservation (misses the 0.712 breach) |
| test_rotation_run_is_valid_and_reproducible | Rotation runs on synthetic data; deterministic | Real-data validity, costs, look-ahead |
| test_rotation_gold_switch_helps_in_tse_crash | Switch ≥ no-switch on one synthetic crash path | Robustness across regimes (one seed/scenario) |

**Missing regression tests (recommended, not added per audit rules):** bfill leakage
guard (assert zero bfill rows in-window), cap enforcement on the full rotation path,
cost accounting vs hand-computed values, benchmark index identity (strategy dates ==
benchmark dates), gold-ETF corporate-action sanity (max daily jump check), a
frozen-parameter OOS harness that fails if sweep scope touches the test window, and a
"no Open-price usage in execution" static check to enforce the claimed convention.

**AUDIT_REPORT.json sufficiency:** it embeds exact stats, the pytest log, and verdicts
per step, but no code hash, data hash, seed, or package versions. As demonstrated by
findings L1/L2, `overall_pass: true` **can** occur despite a fatal test-set integrity
flaw, because no step checks parameter provenance. PASS here means "internal
consistency checks succeeded", not "free of look-ahead/overfit".

---

## 12. Main blockers and severity-ranked findings

| Sev | ID | Finding | Impact on claims | Evidence |
|---|---|---|---|---|
| **HIGH** | L1/L12 | Parameters (120/40/0.10) and strategy identity selected on the 2022–2025 test window (sweep.py:70-79) | All 2022–25 headline returns and Sharpe are selection-inflated; magnitude unknowable without a clean re-selection | sweep.py:70-79; config.py:108-110 |
| **HIGH** | L2 | "Pure OOS 2024–25" certification is circular; AUDIT_REPORT PASS is achievable despite it | The strongest validity claim of the project is false as stated | audit.py:110-132 vs sweep.py:72 |
| **MEDIUM** | L3/L9 | Execution is close-to-close + flat gap penalty, not open-T+1; no price-limit/queue/halt modeling (`PRICE_LIMIT` unused) | "Honest execution" overstated as a mechanism; measured average bias is conservative for stocks, unmeasurable for gold/USD | main.py:155; rotation_backtest.py:136; config.py:84 |
| **MEDIUM** | §10 | Rotation-over-momentum edge not statistically significant (t=1.01, p≈0.31) | The rotation-specific claim (+31pp) may be noise; core momentum/gold exposure is the real driver | paired-diff computation |
| **MEDIUM** | §8 | Portfolio averages 45% gold / 35% USD / 1% TSE | "Multi-asset rotation" framing overstates diversification; return is a gold-trend return with crash-avoidance | weights_rotation.csv |
| **MEDIUM** | L10/§4 | TSE benchmark: survivorship + no dividends; gold series possibly unadjusted (`close` over `adj_close`) | Relative comparisons vs TSE flatter the strategy; gold B&H may contain corporate-action jumps | data_engine.py:29-41; fetch_real_legs.py:40-42 |
| **MEDIUM** | L6 | RL preprocessing normalizes with full-sample statistics (test included) | Any future RL-enabled headline would leak; currently absent | rl_agent.py:81-89 |
| **LOW** | §8 | 70% cap breached post-switch (observed 0.712) | Documented constraint not enforced on all paths | rotator.py:86-91; weights_rotation.csv |
| **LOW** | §3 | Stale `equity_momentum.csv`/`report_momentum.json` (416.74%) don't match current-code headline (407.57%) | Artifact/reproducibility confusion | .cache/trading/* timestamps + recomputation |
| **LOW** | §3 | 252-vs-230 annualization/Sharpe convention | Absolute ann% and Sharpe mildly optimistic | backtester.py:33,37 |
| **LOW** | L4/L5/L8 | Day-1 hist includes day-0 return; bfill theoretical (0 hits); guard-peak inconsistency | Negligible measured impact | main.py:97; data_engine.py:69-70; rotation_backtest.py:76-90 |

**Blockers to calling Phase 17 "validated":** (1) no parameter provenance / frozen-OOS
record; (2) execution realism limited to a flat penalty without limit/queue handling;
(3) benchmark construction gaps (dividends, survivorship, gold corporate actions).

---

## 13. Recommendation for Kronos and TSETMC

**Decision: category A + D — validate the existing strategy (A) and investigate
execution, data quality, and benchmark construction (D) before any new model
experiments. Categories B (pretrained model challenger) and C (macro features) are
deferred, not rejected. Category E (stop) is not supported.**

Evidence:

* **Against E:** every headline number reproduces exactly; frictions are conservative
  on average (gap penalty far exceeds the measured mean gap); the strategy survives
  ×2-cost + freeze across all 20 freeze seeds tried; absolute profitability is
  resampling-robust (bootstrap P(cum<0)=0.000). A real investable-looking phenomenon
  exists here (long-horizon trend allocation into gold with crash avoidance), even
  after discounting for selection bias.
* **Against B (Kronos fork, github.com/mbabayi574/tsetmcPredictor) right now:** the
  repo is a fork of shiyu-coder/Kronos (decoder-only K-line foundation model,
  pretrained on 45 exchanges, AAAI 2026) with fine-tuning scripts and a Qlib demo
  backtest whose own README warns it lacks production costs and factor controls. This
  audit shows the live problem is **not** bar-level alpha extraction: the ML layer
  added nothing (EXECUTIVE_SUMMARY §2; the prior 16 phases found signal-to-noise ≈ 0
  on daily TSE data), and the actual driver is slow asset allocation. Bolting a
  pretrained candlestick model onto the same contaminated test window would add
  compute, not evidence. Precondition for B: the frozen-parameter, genuinely-OOS
  harness from §14 step 1–3.
* **Against C (github.com/Mohammad-G4D/TSETMC) right now:** its public subset is a
  data pipeline (TSETMC fetchers, macro drivers: commodities/DXY/USD/YTM/liquidity,
  Persian-calendar features, ADF filtering, Optuna + TimeSeriesSplit walk-forward
  XGBoost); the core feature-engineering and price-adjustment modules are explicitly
  private/absent. Its ideas are useful **for the data-quality and benchmark work in D**
  (imputation, adjusted-price handling, macro context for gold/TSE), but adding macro
  features to a strategy whose parameters were tuned on the test set compounds
  selection bias instead of reducing it.
* **Why A+D first:** the audit's HIGH findings are all validation/data problems, not
  modeling problems. Engineering time now has far higher information value on
  (1) clean OOS re-selection, (2) true open-price execution with limit-day handling,
  (3) dividend/corporate-action-adjusted benchmarks than on any new model.

---

## 14. Exact next steps (ordered by expected information value ÷ engineering cost)

1. **Clean re-selection protocol (hours, highest value).** Re-run `sweep.py`
   restricted to ≤2023, freeze the winning parameters in a versioned config, and
   evaluate 2024–2025 exactly once. Report both results side by side. Directly
   resolves L1/L2 with essentially zero new code.
2. **Regenerate or archive stale momentum artifacts (minutes).** Re-run
   `main.py --mode momentum` with the current engine, or delete/relabel the stale
   `equity_momentum.csv`/`report_momentum.json` to remove the 416.74-vs-407.57
   discrepancy.
3. **True open-price execution audit (1–2 days).** The parquet already contains `Open`
   per stock. Recompute strategy returns under actual open→close execution of T+1
   (TSE leg) versus the current close+penalty convention; report the delta; add ±5%
   limit-day detection as an untradeable-flag sensitivity. Resolves L3/L9 with data
   on hand; no downloads needed.
4. **Benchmark hygiene (1–2 days + external data).** (a) Rebuild the TSE benchmark
   with dividends if a source is available; else quantify the distortion band
   (e.g., ±2%/yr). (b) Audit `gold_real.csv` against `adj_close`/fund NAV for capital
   changes and re-run gold B&H on the adjusted series.
5. **Fix the Risk-Off cap breach + add the §11 regression tests (hours).** Re-apply
   `normalize_weights` (or cap gold) inside `risk_off_weights`; add the missing
   tests. This is a small strategy change — recommended, but it must be a deliberate,
   documented decision, not silent.
6. **Pre-registration experiment ledger (ongoing, cheap).** Record every experiment
   (variant, parameter set, window) before running; publish the count with every
   headline. Converts the unquantified multiple-testing problem into a measurable one.
7. **Only after 1–3:** slot a Kronos fine-tune (repo B) into the now-clean harness as
   a challenger for the *stock-leg signal only*, and mine repo C's pipeline ideas for
   macro context — both against the frozen-OOS protocol and the same cost model.

---

**OVERALL VERDICT: PHASE17_PROMISING_BUT_UNVERIFIED**

*(Headline metrics reproduce exactly and modeled frictions are conservative, but the
test window was used for parameter and strategy selection, the "pure OOS" proof is
circular, and the rotation-specific edge is not statistically significant; validation
must precede any new modeling.)*











