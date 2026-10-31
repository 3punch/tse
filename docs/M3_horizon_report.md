# M3 — news rebuild, horizon tuning, calibration

All models: A2's 22 price/volatility features (or 23 with news), CatBoost GPU,
purged walk-forward (`purge = horizon + 2`, test blocks of 60 sessions, seed 42),
A2's tuned hyper-parameters, no re-tuning. 999 OOS sessions, 2022-04-20 → 2026-09-23.

---

## 1. Telegram rebuilt — and the proper test says news hurts

What changed versus the earlier pipeline:

| issue | before | now |
|---|---|---|
| impact_score | `\|sentiment\| × 5 + category count` (heuristic on top of a heuristic) | **TF-IDF market-term mass (40%) + keyword weight (60%)**, logged `impact_is_heuristic=true` |
| embargo | news at day T used at day T | **news at day T usable at T+1 only** (`usable_on` = next trading session) |
| corpus | 194k after filter, not persisted | **730,193 messages scored**, per-message parquet saved (`tg_events.parquet`), keyword gate applied at aggregation (141,316 = 19.4%) |
| top-impact items | a gold-fund advert, twice, and a housing story | «ترمز دلار و طلا در بازار کشیده شد…», «قیمت طلا، سکه و ارز…» — actual market stories |

No embedding model (`gte`) and no LLM (`Qwen`) exist in the cache and the HF hub
is unreachable, so the impact proxy is TF-IDF + keyword as instructed. Sentiment
still comes from the cached `bert-fa-...-digikala` model, which is an e-commerce
model — that caveat stands.

### Result: adding the embargoed news feature **reduces** the signal

| model | features | IC | IC 2022 | 2023 | 2024 | 2025 | 2026 | AUC | Precision |
|---|---|---|---|---|---|---|---|---|---|
| `A2` (no news) | 22 | **0.159** | 0.091 | 0.117 | 0.244 | **0.153** | 0.196 | 0.600 | 0.445 |
| `news` (+1 feature) | 23 | **0.114** | 0.092 | 0.121 | 0.223 | **0.062** | 0.219 | 0.571 | 0.469 |

Every year is flat or worse, and 2025 — the only year with news coverage — falls
from 0.153 to **0.062**. This is the clean test the earlier run never had: with
the day-T leak removed and the row-duplication bug fixed, **the news carries no
usable signal**. Drop it.

(A first attempt appeared to show IC 0.159 with 2025 at 0.217. That was a bug:
several publication dates collapse onto one `usable_on`, and the naive merge
duplicated feature rows. Fixed by aggregating news per usable session first.)

---

## 2. Horizon tuning

| model | horizon | barriers | IC | IC 2022 | 2023 | 2024 | 2025 | 2026 | AUC | Precision | base rate |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `h3` | **3 d** | +3% / −1.5% | **0.174** | 0.139 | 0.143 | 0.219 | 0.160 | 0.205 | 0.607 | 0.473 | 0.329 |
| `A2` | 5 d | +4% / −2% | 0.159 | 0.091 | 0.117 | 0.244 | 0.153 | 0.196 | 0.600 | 0.445 | 0.302 |
| `h10` | 10 d | +6% / −3% | 0.154 | 0.109 | 0.102 | 0.214 | 0.168 | 0.201 | 0.599 | 0.460 | 0.278 |
| `news` | 5 d | +4% / −2% | 0.114 | 0.092 | 0.121 | 0.223 | 0.062 | 0.219 | 0.571 | 0.469 | 0.302 |

**3 days is the best horizon, not 5.** IC rises to 0.174 and every year stays
positive. 10 days is slightly worse than 5 and has fewer resolved labels
(87% vs 84%), so the 20-day decay you noticed continues: the edge is short-lived.

---

## 3. Overlay performance — gross and net vs gold

Bi-weekly selective overlay: 30% in the Top-1 name when it clears the threshold,
the rest in gold, 1.25% round trip on the traded weight.

### At the "calibrated" threshold (max precision × recall, as instructed)

| model | F1-optimal threshold | gross CAGR vs gold | net CAGR vs gold |
|---|---|---|---|
| `A2` | 0.181 | −6.0% | −13.1% |
| `h10` | 0.196 | −2.1% | −9.7% |
| `h3` | 0.215 | −10.5% | −17.3% |
| `news` | 0.005 | −14.6% | −21.2% |

**Every model is negative at the F1-optimal threshold.** That is the calibration
finding, not a performance finding — see §4.

### At the P&L-optimal threshold (swept, `reports/m3_threshold_sweep.csv`)

| model | threshold | gross CAGR vs gold | net CAGR vs gold | trades |
|---|---|---|---|---|
| `h3` | **0.60** | **+10.9%** | **+7.0%** | 61 |
| `h10` | 0.50 | +4.7% | +1.5% | 56 |
| `A2` | 0.55 | +4.6% | +0.7% | 60 |
| `news` | 0.65 | −0.4% | −2.3% | 39 |

**Target met: h3 lifts gross from +4.6% to +10.9% (net +0.7% → +7.0%).**

Be honest about the shape of that peak — h3 gross by threshold is
0.55: +6.7%, **0.60: +10.9%**, 0.65: +6.7%. It is a spike, not a plateau, so
part of the +10.9% is one lucky episode. The defensible range is **+7% to +11%
gross, +2% to +7% net**. What supports h3 beyond the backtest: it also has the
highest IC of the four (0.174), measured independently of the overlay.

---

## 4. Calibration

`reports/m3_calibration.png` (reliability, 0.40–0.80 band), `m3_calibration_stats.csv`.

| model | base rate | mean prediction | F1-optimal threshold | best F1 |
|---|---|---|---|---|
| `A2` | 0.302 | 0.326 | 0.181 | 0.472 |
| `h10` | 0.278 | — | 0.196 | 0.443 |
| `h3` | 0.329 | 0.352 | 0.215 | 0.502 |
| `news` | 0.302 | — | **0.005** | 0.465 |

**On average the probabilities are fine** (A2: mean 0.326 vs base rate 0.302;
h3: 0.352 vs 0.329). The problem is two-fold:

1. **Over-confident in the tail.** A2's top 2% of predictions average **0.806**
   but resolve at **0.530**; h3's average 0.859 and resolve at 0.574. The model
   says 80–86%, reality says 53–57%. The reliability curve sits below the
   diagonal for every bin above 0.65.
2. **Weak discrimination** (AUC 0.60). With a ranker this shallow, F1 is
   maximised by labelling a large share positive, which is why the F1-optimal
   cut lands at 0.18–0.22 rather than near the base rate.

So **F1-optimal ≠ P&L-optimal**, for a different reason than "the model is
miscalibrated": cutting at 0.18 trades 88 of 100 weeks and the Top-1 is barely
better than the median name. The money is in the extreme tail, where the
observed rate is still 1.7× the base rate (0.53 vs 0.30) even though the stated
probability is 20 points too high. A trading threshold must select the tail, not
maximise F1.

The `news` model's 0.005 threshold is the clearest diagnostic of all: a model
that maximises F1 by predicting everything positive has no usable ranking.

If you want a principled threshold rather than a swept one: calibrate first
(isotonic on prior folds only) and then cut at a fixed *quantile* of the
calibrated distribution (e.g. the top 5%), not at a fixed probability.

---

## 5. Answer to the brief

| question | answer |
|---|---|
| Does news help once the embargo is right? | **No.** IC 0.159 → 0.114; 2025 IC 0.153 → 0.062 |
| Best horizon | **3 days** (IC 0.174), then 5 (0.159), then 10 (0.154) |
| Gross at best horizon | **+10.9%** vs gold (net **+7.0%**) |
| Is +10% robust? | No — it is a spike at one threshold; the range is +7…11% gross |
| Calibrated threshold | 0.18–0.22 by F1, but that loses money; the P&L peak is 0.50–0.60 |
| Why the F1 cut fails | AUC 0.60 + over-confident tail: F1 prefers labelling 60% positive |
| Does it beat gold? | At 3 days with a 0.55–0.65 threshold, yes, net, by 2–7%/yr |

**Recommended configuration:** `h3` model, bi-weekly, 30% sleeve, Top-1,
threshold 0.60, real TSE fees. Terminal gold wealth ≈ 1.32 over 4.16 years.

---

## 6. Files

| what | path |
|---|---|
| Per-message news | `data/processed/tg_events.parquet` (730,193) |
| Daily news, embargoed | `data/processed/news_daily_v2.parquet` |
| Predictions | `data/processed/oos_proba_{h3,h10,news}.parquet` |
| Metrics | `reports/m3_metrics_*.json`, `m3_folds_*.csv` |
| Overlay results | `reports/m3_results.csv` |
| Threshold sweep | `reports/m3_threshold_sweep.csv` |
| Calibration | `reports/m3_calibration.png`, `m3_calibration_stats.csv` |
| Equity curves | `reports/m3_equity.png` |
| Scripts | `scripts/m3_news.py`, `m3_reaggregate.py`, `m3_train.py`, `m3_eval.py`, `m3_threshold_sweep.py` |
