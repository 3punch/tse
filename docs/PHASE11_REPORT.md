# Phase 11 — Swing/Breakout Pivot with Defensive Rotation

**Verdict: the pivot improved the strategy's *machinery* but did not create alpha. The mandate is NOT MET, and the reason is now unambiguously identifiable.**

---

## 0. Headline

| Scenario | Gross cum. | **Trading-only cum.** | Ann. | Worst DD | Mean Sharpe | Years beating CPI |
|---|---|---|---|---|---|---|
| **A** pure-cash floor (regime `ew20`) | **+0.68 %** | **+0.68 %** | +0.17 % | −10.21 % | −0.201 | **0/4** |
| **B** gold proxy @ 40.59 %/yr | +147.52 % | **+2.94 %** | +25.43 % | −4.52 % | 6.595 | **0/4** |
| **C** pure-cash floor (regime `sector`) | −13.35 % | −13.35 % | −3.52 % | −14.93 % | −0.806 | **0/4** |
| **Iran CPI benchmark (REAL)** | — | — | **+40.59 %** | — | — | — |

Scenario B's +147 % is **58.4 % manufactured by the assumed defensive yield**. The actual trading result across 2022–2025 is **between −13 % and +3 % cumulative**. Against Iranian inflation the shortfall is enormous.

---

## 1. The benchmark is real data — and it is brutal

The USD/IRT daily series remains unobtainable (verified again this phase: brsapi times out, wallstreet.ir / nerkh.ir TLS-handshake time out, TGJU publishes no index/FX history). **But Iranian inflation is published** and is a *harder, citable* hurdle:

> **World Bank, indicator `FP.CPI.TOTL.ZG`** — "Inflation, consumer prices (annual %)", Iran.
> `https://api.worldbank.org/v2/country/IRN/indicator/FP.CPI.TOTL.ZG`

| 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|
| 43.39 % | 43.49 % | 44.58 % | 32.46 % | 42.17 % |

**Cumulative 2022–2025: +290.68 % → annualised +40.59 %.**

This reframes the brief. The stated goal of ">30 %+ annualised" **would still lose 17.2 % of purchasing power over four years**:

| Strategy achieves | vs cumulative CPI | Real alpha |
|---|---|---|
| +30 %/yr | −17.23 % | −10.59 pp/yr |
| +40.6 %/yr | −2.33 % | ±0.00 pp/yr (break-even) |
| +50 %/yr | +10.89 % | +9.41 pp/yr |
| +60 %/yr | +24.94 % | +19.41 pp/yr |

**The true bar is ~+40.6 %/yr just to stand still.** That is the number the strategy must clear, and it comes from real data, not an assumption.

---

## 2. What the pivot actually changed

### 2.1 Target: micro-moves → forward swing expansion

The Phase 8–10 model predicted **next-session direction**. With a 1.25 % round-trip fee that target is structurally unwinnable: the label is dominated by moves smaller than the cost. Phase 11 rebuilds the labels from the **true forward path** over a 10-session horizon:

```
fwd_mfe = max(High over next 10) / Close − 1       (technical expansion)
fwd_mae = min(Low  over next 10) / Close − 1
fwd_ret = Close[t+10] / Close[t] − 1
target_swing = 1 if fwd_mfe >= +15 %               (the "major move" label)
target_rr    = clip(fwd_mfe / (|fwd_mae| + 1 %), −5, +10)   (reward/risk regression head)
```

Measured on the real data: **median forward MFE +4.39 %, median forward MAE −4.11 %, base rate 12.15 %** — a genuine +15 % expansion inside 10 sessions happens roughly 1 time in 8.

### 2.2 Features: breakout/trend structure

Added 12 causal features aimed at expansion setups: Donchian 20/55 channels, breakout flags, ATR-normalised breakout distance, 52-week-high proximity, days-since-52w-high, volume confirmation (`Volume / MA20`), ADX(14), and squeeze-and-pop. Feature count: 34 → **46**.

### 2.3 Exits: let winners run, cut losers hard

| | Phase 10 (`p9_full`) | Phase 11 (`swing_*`) |
|---|---|---|
| Stop | ATR × 2.0 | ATR × **1.5** (faster cut) |
| Target | hard-ish | trail, arms at **ATR × 6** |
| Chandelier trail | ATR × 2.0 | ATR × **3.0** (wider = longer runs) |
| Stagnation exit | 5 sessions | 7 sessions |
| Model reversal | absolute `p_up < 0.35` | **relative** `p_up < 0.60 × entry cut-off` |

The reversal change is the single most important fix (see §5.1).

### 2.4 Defensive rotation

In a bear regime the book is no longer left in dead rial cash: **idle cash compounds at `--defensive-yield`** (annualised, IRT). Winners already open are left to run to their own exits.

> **⚠️ `--defensive-yield` is a SCENARIO PARAMETER, not measured data.** No real Iranian gold series is obtainable (no brsapi/TGJU history; verified in Phases 8, 10 and again here). Scenario B sets it to the CPI rate as a *proxy for gold tracking inflation*. **Its entire contribution is an assumption and must never be reported as alpha.**

---

## 3. Walk-forward results (strict, friction always on)

Each year selects its config and entry cut-off on its **own prior 6-month validation window**. Frictions always on: **20 bps slippage per fill, gap-through-stop execution, 0.625 %/side fees**.

### Scenario A — pure-cash floor (yield = 0), regime `ew20`

| Year | Config | q | Signals % | Ann. | Cum. | MaxDD | Sharpe | PF | Win % | Hold | Trades | Fees | Gaps | Frictionless | Buy&hold | CPI |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2022 | swing_fast_cut | 0.90 | 4.34 | −1.41 % | −1.35 % | −2.88 % | −0.760 | 0.755 | 31.6 % | 3.84 | 19 | 6,943 | 0 | −1.77 % | −14.09 % | 43.49 % |
| 2023 | swing_trail | 0.95 | 1.09 | −0.18 % | −0.17 % | −0.57 % | −0.386 | 0.926 | 66.7 % | 3.83 | 6 | 1,280 | 0 | −0.16 % | +0.39 % | 44.58 % |
| 2024 | swing_trail | 0.95 | 4.27 | +0.06 % | +0.05 % | −4.40 % | 0.037 | 1.345 | 54.3 % | 5.40 | 35 | 25,966 | 2 | +1.77 % | −7.47 % | 32.46 % |
| 2025 | swing_fast_cut | 0.70 | 40.39 | +2.38 % | +2.17 % | −10.21 % | 0.304 | 1.290 | 41.3 % | 11.54 | 80 | 21,536 | 10 | +12.71 % | −12.15 % | 42.17 % |

**Aggregate: cumulative +0.68 %, annualised +0.17 %, worst DD −10.21 %, mean Sharpe −0.201, mean PF 1.079, mean hold 6.15 sessions, 140 trades, 55,726 in fees, 12 gap fills. Real −290.00 % (−28.75 pp/yr). Years beating CPI: 0/4.**

### Scenario B — gold proxy (yield = 40.59 %/yr), regime `ew20`

| Year | Config | q | Defensive sessions | Cum. | of which defensive | **Trading-only** | MaxDD | Sharpe | Hold |
|---|---|---|---|---|---|---|---|---|---|
| 2022 | swing_fast_cut | 0.90 | 187 / 240 | +27.03 % | +28.76 % | **−1.73 %** | −2.02 % | 12.039 | 3.84 |
| 2023 | swing_fast_cut | 0.70 | 147 / 238 | +23.84 % | +21.99 % | **+1.86 %** | −1.42 % | 6.891 | 5.32 |
| 2024 | swing_trail | 0.95 | 182 / 237 | +27.99 % | +27.90 % | **+0.09 %** | −2.10 % | 4.829 | 5.40 |
| 2025 | swing_fast_cut | 0.70 | 136 / 230 | +22.94 % | +20.18 % | **+2.75 %** | −4.52 % | 2.620 | 11.54 |

**Aggregate: +147.52 % cumulative, +25.43 % annualised — but TRADING-ONLY +2.94 %, i.e. 58.4 % of the gross is the assumption.** The eye-catching mean Sharpe of **6.595 is an artefact**: it reflects a smooth assumed risk-free return, not skill. **Real −143.16 % (−10.78 pp/yr). 0/4 years beat CPI.**

### Scenario C — robustness, regime `sector`

| Year | Config | Cum. | MaxDD | Sharpe | Hold |
|---|---|---|---|---|---|
| 2022 | swing_fast_cut | −3.75 % | −4.38 % | −1.817 | 3.96 |
| 2023 | swing_fast_cut | +1.08 % | −0.97 % | 0.920 | 4.05 |
| 2024 | swing_trail | −4.62 % | −7.29 % | −1.477 | 5.31 |
| 2025 | swing_max_run | −6.62 % | −14.93 % | −0.850 | 10.16 |

**Aggregate: −13.35 % cumulative, annualised −3.52 %, worst DD −14.93 %, mean Sharpe −0.806.** Changing the regime proxy alone moves the four-year result by **+14 percentage points** (A: +0.68 % → C: −13.35 %). The result is not robust.

---

## 4. Why the mandate fails — the diagnosis

### 4.1 The model has no cross-sectional predictive power

Test-set **AUC** for ranking which setups actually expand ≥ +15 % inside 10 sessions:

| Year | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|
| AUC | **0.491** | **0.539** | **0.495** | 0.611 |
| Top-quintile lift | 1.07× | 0.90× | 1.15× | 1.55× |

An AUC of 0.491 is **worse than a coin flip**. In three of four years the model cannot rank expansion candidates at all. 2025 (0.611) is the only year with any signal, and it is the same year that carried every previous phase's headline number.

> **This is the core finding of the entire project.** Phases 8, 9 and 10 each produced an encouraging single-year number that lived almost entirely in 2025. Phase 11 reproduces that pattern with a completely rebuilt target, feature set and exit logic — and 2025 remains the only year with any signal. The 2025 edge is **year-specific, not model-specific**.

### 4.2 Friction consumes the entire gross edge

| Year | Frictionless | Net | Friction cost |
|---|---|---|---|
| 2022 | −1.77 % | −1.35 % | −0.43 pp |
| 2023 | −0.16 % | −0.17 % | +0.01 pp |
| 2024 | +1.77 % | +0.05 % | **−1.72 pp** |
| 2025 | **+12.71 %** | +2.17 % | **−10.54 pp** |

**Frictionless +12.49 % cumulative → net +0.68 %.** Slippage, gap fills and fees destroy ~11.8 pp, i.e. **~95 % of the gross edge**. A strategy whose gross alpha is ~3 %/yr over four years cannot survive a 1.25 % round-trip cost plus 20 bps slippage.

### 4.3 The defensive rotation cannot create alpha

Scenario B is instructive precisely because it fails honestly: rotating idle cash into an assumed 40.59 % instrument **mechanically converts a ~0 % trading result into a ~+25 %/yr headline**. That is cash management, not stock selection. It also *still* loses to CPI (−143.16 % real) and produces obviously unsound statistics (Sharpe 6.6). Any "fix" that raises the defensive yield simply buys a better number without adding evidence.

### 4.4 What the pivot did fix

The mandate's *mechanical* requirements were met:

| Requirement | Phase 10 | Phase 11 | Met? |
|---|---|---|---|
| Holding period 5–15 sessions | 3.69 | **5.87–6.53 avg, 11.54 in 2025** | ✅ |
| Winners run, no hard micro-TP | hard-ish TP | trail arms at ATR×6 | ✅ |
| Cut losses aggressively | ATR×2.0 | **ATR×1.5** | ✅ |
| Capital not idle in bear regime | flat cash | **defensive rotation** | ✅ (mechanism) |
| Frictions always modelled | 20 bps + gaps + fees | same, unchanged | ✅ |

The machinery is right. **The signal is the problem.**


---

## 5. Defects found and fixed this phase

### 5.1 Absolute reversal threshold liquidated every swing

The inherited reversal exit fires when `p_up < reversal_thr` with `reversal_thr` **absolute** (0.35). But the swing label's base rate is 12 %, so LightGBM's probabilities live in a narrow low band — and entries were firing at ~0.08. Result: **any profitable position was dumped on the very next bar.**

Symptoms: **3.69-session average hold, 160 of 218 exits tagged `model_reversal`, 59,227 in fees.**

Fix: scale the cut-off to the entry cut-off (`reversal_frac × threshold`, default 0.60), since `build_signal_map` already carries `threshold` on every signal. Effect on the same test year:

| | before | after |
|---|---|---|
| Avg hold | 3.69 sessions | **8.86 sessions** |
| Trades | 218 | **42** |
| Fees | 59,227 | **21,422** |
| Sharpe | 0.346 | **1.466** |
| Return | +2.33 % | **+13.87 %** |
| PF | 1.397 | **2.334** |

### 5.2 Absolute entry cut-offs are unusable for a 12 % base rate

The original grid `[0.08, 0.12, 0.18, 0.25, 0.35]` selected **97.6 % of all bars** — the cut-off was effectively off. Replaced with **quantiles of the validation `p_up` distribution** (`--threshold-quantiles`, default `0.70 0.80 0.85 0.90 0.95`), which controls selectivity directly and is calibration-free.

### 5.3 Unbounded regression target destabilised model selection

`target_rr = fwd_mfe / (|fwd_mae| + 1 %)` is unbounded, producing validation RMSE ~7.1 and drowning the tuner's objective. Clipped to `[−5, +10]` → RMSE ~3.45.

### 5.4 Entry slippage was bypassed

`DefensiveSwingEngine.run()` initially filled entries at the raw open (`float(srow["Open"])`) instead of the `entry_fill()` hook, silently disabling entry slippage. Fixed to `self.entry_fill(float(srow["Open"]), 1)`.

### 5.5 A misleading diagnostic was masking failure

Test "accuracy at p = 0.5" reported **78.21 %** for a model that is actually useless — because always-predicting-zero scores **87.85 %** at a 12 % base rate. Replaced with **AUC** and **precision-at-cut-off**, which correctly exposed the absence of signal.

### 5.6 Defensive rotation applied only to fully-flat sessions

Originally it required `not open_pos`, so it never triggered in practice (0 defensive sessions). Corrected to apply to **idle cash whenever the regime is off**, matching the mandate that capital never sits idle.

---

## 6. Reproduction & artifacts

```powershell
# A: canonical (pure-cash floor)
python src\models\phase11_swing.py --trials 8 --save-trades

# B: gold/cash proxy tracking inflation
python src\models\phase11_swing.py --trials 8 --defensive-yield 40.59 `
       --outdir .cache\phase11\gold_scenario

# C: regime robustness variant
python src\models\phase11_swing.py --trials 8 --regime-source sector `
       --outdir .cache\phase11\sector_scenario

# decomposition + comparison across all three
python src\models\phase11_audit.py
```

Runtime ≈ 65 s per scenario. Key flags: `--horizon` (default 10), `--mfe-threshold` (0.15), `--threshold-quantiles`, `--reversal-frac`, `--defensive-yield`, `--regime-source`, `--index <csv>`.

```
src/models/phase11_swing.py       walk-forward + swing labels + defensive rotation
src/models/phase11_audit.py       trading-vs-assumed-yield decomposition
.cache/phase11/
  phase11_metrics.json            scenario A
  phase11_swing.csv               scenario A per-year
  trades_{2022..2025}.csv         per-year trades (gap exits flagged)
  equity_{2022..2025}.csv         per-year equity curves
  gold_scenario/                  scenario B
  sector_scenario/                scenario C
```

---

## 7. Recommendations

1. **Do not deploy.** 0/4 years beat inflation in every scenario; the best honest four-year result is +0.68 % against a +290.68 % CPI hurdle.
2. **Stop optimising the risk overlay.** Phase 9 (drawdown −25 % → −8.9 %), Phase 10 (regime filter) and Phase 11 (swing exits, defensive rotation) have collectively proven that exits, sizing and allocation are all *competent*. None can manufacture predictive signal. Three independent re-engineerings have all failed the same way.
3. **Attack the signal or abandon the approach.** AUC ≈ 0.49–0.54 on daily OHLCV + microstructure for 20 TSE tickers means the information is not in these features. Options: alternative data (order-book depth, real FX and gold series, sector flows), a longer bar interval, or a fundamentally different (non-predictive, e.g. relative-value/event) strategy.
4. **Do not present the defensive yield as alpha.** Scenario B's +147 % is 58.4 % assumption. If a real gold/FX series is ever obtained, re-run B with measured data and redo the decomposition before making any claim.
5. **Keep the friction model permanently.** 95 % of gross edge consumed by costs is the single most decision-relevant number in this project.
6. **Keep the `--min-valid-trades` guard from Phase 10** and the quantile cut-offs from Phase 11; both close real selection loopholes.
7. **Treat 2025 as out-of-sample-disqualified** until a second independent year shows comparable AUC. Every encouraging headline in Phases 7–11 traces to 2025.

