# KEY NUMBERS — every figure quoted anywhere in this repo

One page, so nobody has to hunt through eleven reports. Every number here has a source
report and a script. If a number is not in this table, do not quote it.

All dates are Gregorian. Currency is rial unless stated.

---

## 1. Benchmarks — the thing everything is measured against

| | value | period | source |
|---|---|---|---|
| Gold 18k, CAGR | **+83.4%/yr** | 2021-10 → 2026-10 (panel window) | `data/raw/iran_market_daily.parquet` |
| Gold 18k, CAGR (long) | **+45.6%/yr** — needs re-run | 2013 → 2026, 13.6 y | old run used `gerami` (1-gram coin); corrected source is `data/raw/tgju/geram18.parquet` |
| Gold, total multiple | **23.91×** | 2021-10 → 2026-10 | panel |
| EW 20-stock universe, cumulative | **−11.7%** | 2021 → 2026 | `panel_v2.parquet` |
| Gold, cumulative same window | **+2,291%** | 2021 → 2026 | `gold_daily.csv` |
| Years the universe beat gold | **0 of 6** | 2021–2026 | `PROJECT_FULL_REPORT.md` §0 |
| Days stocks beat gold | 44.8% | 2021–2026 | `high_conviction_stocks.md` |
| Months stocks beat gold | 26.9% | 2021–2026 | same |
| Quarters stocks beat gold | 17.4% | 2021–2026 | same |

The universe lost to gold by 26–172 pp **every year**. That is the wall.

---

## 2. Stock selection — the real edge, and why it does not pay

Decomposition, 843 dev sessions, 3 sessions forward, all figures vs the same realized return:

| component | mean | t | 90% CI |
|---|---|---|---|
| Top-1 vs equal-weight universe | **+0.575%** | **4.51** | **[+0.35%, +0.77%]** |
| Universe (EW) vs gold | **−0.438%** | −1.64 | [−0.87%, +0.01%] |
| Top-1 vs gold | **+0.138%** | 0.45 | [−0.38%, +0.63%] |

Identity holds exactly: `0.5753% = 0.1376% − (−0.4377%)`, residual 8.7e-19.

| | value |
|---|---|
| Round-trip cost (main) | **1.25%** |
| Round-trip cost (stress) | **2.60%** |
| Break-even gross per trade, participation 0.10 | **1.496%** |
| Break-even gross per trade, participation 0.30 | **3.139%** |
| Best measured per-trade gross (h=2) | **+0.27%** |
| Shortfall | **5.5× to 11.6×** |
| M5 pre-registered net, dev, 1.25% | **−1.9%/yr** |
| M5 CI on that net | **[−9.2%, +6.6%]** |
| M5 holdout 2026 net | **−1.9%**, 2 trades |
| M5 holdout 2026 IC | **+0.267** |

**Quote +0.575% as selection alpha and +0.138% as the net against gold.** The +0.118%
figure that appears in M6 is 0.02 pp of NaN/name-lookup bookkeeping — superseded.

---

## 3. Horizon decay — no holding period rescues it

| horizon | IC | Top-1 mean excess vs gold | CI lower |
|---|---|---|---|
| 1d | — | +0.20% | < 0 |
| 2d | — | **+0.27%** (best) | < 0 |
| 3d | 0.103 | +0.118% | −0.41% |
| 4d | **0.116** (IC peak) | +0.05% | < 0 |
| 5d | 0.106 | +0.038% | −0.71% |
| 10d | 0.09 | **−1.21%** | −2.43% |
| 20d | 0.07 | **−3.59%** | −5.10% |

The ranking outlives its economic value: IC peaks at h=4 and holds to day 10, while the
Top-1 mean turns **negative at day 6**. No horizon has a CI lower bound above zero.

---

## 4. Statistical power — the study cannot resolve the effect it is looking for

| | value |
|---|---|
| MDE at 3d | **1.00%** per trade |
| Independent trades available | 281 |
| Trades needed to resolve 0.118% | **~20,260** |
| Years that would take | **~250** |
| Underpowered by | **8.5×** |

---

## 5. Wrapper strategy (coin ↔ bullion) — RETRACTED

| | value |
|---|---|
| In-sample, best window (60d), 1% spread | **+2.8%/yr** vs gold |
| Median across 11 windows | **−0.1%/yr** |
| Windows positive | **5 of 11** |
| Walk-forward, cumulative 2018–2026 | **−11.1%** vs gold |
| Verdict | **RETRACTED — do not quote** |

The +5.1%/yr at a 0.5% spread and the "+72.7% switching beats holding" figure are also
withdrawn. What survives is diagnostic only: the coin premium is a **trend** (AR(1) 0.985),
so a "buy the cheap wrapper" rule never fires (0.0% of dev days at z < −1).

---

## 6. IME gold funds — best cost coverage, unproven tradability

| | value |
|---|---|
| Exchange round trip | **0.23%** (0.116% buy + 0.11875% sell) |
| Funds in cross-section | 29 (lotus excluded — dead, 20% CV) |
| Days | 150 (2026-02-22 → 2026-10-21) |
| Pooled IC (premium z vs 5d forward change) | **−0.383** |
| IC on non-stale days only | **−0.413** |
| Gross per signal | **+3.49%** (stale days in), **+4.22%** (stale out) |
| Cost coverage | **15.2× / 18.3×** |
| Funds with negative IC | **27 of 27**, median −0.391 |
| Non-overlapping (every 5th day) IC | −0.275 |
| **Fund-days where entry + all 5 holding days traded** | **249 of 2,947 (8.4%)** |
| Median fund: share of days it trades | **50%** |
| Stale-price days | 29.3% |
| Daily moves > 20% | 62 (max +79.1%) |
| Rows with close outside [low, high] | 72 |
| Rows per fund | **149 — TGJU truncates**, not the launch date |
| P&L backtest | +435%/yr on **15 trades** — do not quote |

**Verdict: NOT RELIABLE.** The signal is a real measurement on ~2,900 observations; the
trade is not demonstrable, and the data cannot demonstrate it — 91.6% of the signal sits
on days when the fund did not trade.

---

## 7. High-conviction stock entries — strongest stock-line evidence, still not deployable

Rule: default gold; buy Top-1 for 3 sessions only when calibrated probability > T;
entry at next open; 1.5% cost. Full dev period, gold +83.4%/yr:

| T | trades | days in stocks | CAGR | excess vs gold | avg trade |
|---|---|---|---|---|---|
| 0.60 | 62 | 15% | 70.0% | −13.4% | +0.87% |
| 0.70 | 46 | 11% | 79.7% | −3.7% | +1.20% |
| 0.80 | 25 | 6% | 86.2% | +2.8% | +1.73% |
| 0.90 | 9 | 2% | 94.2% | +10.8% | +4.90% |
| 0.95 | 7 | 2% | 95.8% | +12.3% | +6.46% |

Last-2-years holdout (train ≤ 2024-09, test 419 sessions, gold +173.7%/yr):

| T | trades | excess vs gold | avg trade |
|---|---|---|---|
| 0.55 | 16 | +20.3% | +2.27% |
| **0.60** | **11** | **+28.0%** | **+3.07%**, CI [+0.08%, +6.01%] |
| 0.65 / 0.70 | 9 | +9.5% | +2.15% |
| 0.75 | 4 | −9.8% | −0.04% |
| 0.80 | 2 | −18.0% | −4.52% |
| **0.90** | **0** | 0.0% | — |

**The threshold ordering reverses between periods.** The model never exceeds 0.90 after
2023, so T=0.90 has zero trades in the holdout. A fixed probability cut is not comparable
across regimes — this invalidates the earlier "dose-response" reading.

---

## 8. Allocators — why the designs fail

| design | rebalances/yr | CAGR | gold | excess |
|---|---|---|---|---|
| 3-way, daily re-decide | 138 | 54.7% | 83.4% | **−28.7%** |
| 3-way, every 3 sessions | 51 | 78.6% | 83.4% | **−4.8%** |
| 3-way, every 5 sessions | 31 | 67.9% | 83.4% | −15.5% |
| 22-asset monthly, softmax | — | — | — | worse than quarterly |
| **22-asset quarterly, temp 0.005** | 17 | **+4.5%** | **83.4%** | **−78.9%** |

Intraday (5-minute) version — **every cost gate ends in ruin**:

| min turnover to rebalance | rebalances | terminal wealth | gold |
|---|---|---|---|
| 0.30 | 10,316 | **0.0000** | 20.85× |
| 0.50 | 4,242 | **0.0000** | 20.85× |
| 0.70 | 2,776 | **0.0000** | 20.85× |
| 0.90 | 2,199 | **0.0000** | 20.85× |
| 1.20 | 1,664 | **0.0000** | 20.85× |

Arithmetic: `1,664 × 1.5% × ~1.0 turnover = 2,496%` of the portfolio in costs.

**Cost ceiling:** 12 rebalances/yr = 18% drag; 24/yr = 36%; 100/yr = 150% (ruin).
**Maximum viable frequency in this market is monthly, not hourly.** This is not a modelling
opinion — it is 1.5% × frequency.

---

## 9. News — closed on evidence

| | features | IC | IC 2025 |
|---|---|---|---|
| Without news | 22 | **0.159** | **0.153** |
| With news | 23 | **0.114** | **0.062** |

| | value |
|---|---|
| Telegram corpus | 730,193 messages |
| After keyword gate | 141,316 |
| Mostly-English share | 4.97% (36,290) |
| Of which Press TV | **99.7%** (36,164) — geopolitical, not financial |
| GDELT `"tehran stock exchange"` | **32 articles in 9 months** (~3.5/month) |
| GDELT vs Farsi corpus volume | **0.7%** |
| Sentiment model used | `bert-fa-base-uncased-sentiment-digikala` — e-commerce reviews |
| Gold-fund advert scored | **+0.96** |
| Abduction headline scored | **−1.00** |

---

## 10. Final answer

On 1 billion rial over 5.2 years:

| | multiple | 1 bn → | per year |
|---|---|---|---|
| **Hold gold** | **23.91×** | **23.91 bn** | **+83.4%** |
| Best system built | 1.26× | 1.26 bn | +4.5% |
| Difference | | **−22.65 bn** | **−78.9 pp** |

**Recommendation: hold gold.** Not from resignation — because in this window gold was the
best asset, and the only line with a positive gross edge (IME funds, 15–18× cost coverage)
has unproven tradability.
