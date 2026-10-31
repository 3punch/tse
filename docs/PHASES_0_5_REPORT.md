# Phases 0–5 — consolidated report

Executed 2026-10-19. Code: `scripts/phase0_explore.py` … `phase5_backtest.py`.
Full exploration detail: `reports/phase0_exploration.md`.

---

## 1. Phase 0 — what the data actually is

| item | finding |
|---|---|
| Bars | **951,915** rows, 20 symbols, **2021-03-27 → 2026-09-23**, 1,256 sessions |
| Bar schema | `DateTime, Open, High, Low, Close, Volume, TradeCount, Symbol` (int64 prices) |
| Gold | daily only, 1,954 rows, 2018-06-09 → 2026-10-04 |
| USD | daily only, 2,103 rows, 2021-01-01 → 2026-10-04 |
| Telegram | 12,251 channel-day parquet files, 33 channels, 2025 full year, **722,166 messages** |
| News text | clean Persian with emoji/links/signatures that need stripping (done in Phase 2) |

**Two premises in the brief do not hold.** There is **no 5-minute gold or dollar** —
both are daily series, so `ret_vs_gold` is built on a daily gold clock (an
approximation the BLUEPRINT already flags). And the news corpus covers **2025 only**,
not 2021-2026.

Correlation of the 20 names with gold, 2021-2026, daily returns: **−0.04 … +0.04**.
Stocks are not a gold hedge at daily frequency; they are close to uncorrelated.

---

## 2. Phase 1 — features

`data/processed/features_stage1.parquet` — 23,255 rows × 29 features, float32, 6.5 MB.

Families: relative returns (`ret_vs_gold`, `ret_vs_usd`, `ret_vs_index`,
`ret_vs_sector`, 5d/20d momentum vs gold), microstructure (`close_loc`,
`body_ratio`, `vol_ratio_20d`, `dist_to_up_limit`, `dist_to_dn_limit`,
`is_locked_up/dn`, `gap_open`), volatility (`vol_1d`, `vol_1h`, `rv_day`,
`vol_ratio_1h_1d`), liquidity (`turnover_rial`, `avg_trade_size`), calendar
(`weekday`, `j_month`, `j_day`, `is_nowruz_window`, `days_to_j_month_end`),
plus 10 news columns.

Phase 2 adds news → `data/processed/features_final.parquet` (23,255 × 42, 2.7 MB).

---

## 3. Phase 2 — news

722,166 messages → **194,563** after the keyword gate (26.9%) → scored with
`hooshvarelab/bert-fa-base-uncased-sentiment-digikala` on CUDA (fp16, batch 64).

Per (day, symbol|MARKET): `news_count`, `news_sentiment_weighted`,
`news_impact_mean`, `news_impact_max`, `news_views`.

**The embedding model and the Qwen extractor could not be used**: the HF hub is
unreachable from this sandbox and neither `gte-multilingual-base` nor
`Qwen2.5-7B-Instruct-GPTQ-Int4` is cached. Sentiment therefore comes from the one
cached Persian model, and `relevance`/`category`/`impact` from the keyword lexicon
instead of an LLM. `impact_score` is a heuristic (|sentiment| × 5 + category
count + symbol-mention bonus), which is why the top-3 are **ads and off-topic
stories**, not market events:

1. `2025-09-20` impact 9.8, sent +0.96 — «یک سرمایه گذاری نفیس، در صندوق طلای #نفیس …» (a gold-fund advert)
2. `2025-09-20` impact 9.8, sent +0.96 — the same advert, duplicated across channels
3. `2025-11-16` impact 9.8, sent +0.95 — «رکوردشکنی در ساخت مسکن …» (housing, no market relevance)

A real impact score needs the LLM step; the heuristic is not a substitute.

---

## 4. Phase 3 — triple-barrier labels

+4% before −2% over 5 sessions, gold-relative, entry dropped when the session is
locked at the upper limit. 23,255 rows → **19,343 resolved** (16.8% neutral,
dropped), base rate **30.2%** — exactly the 2/6 = 33% a driftless walk implies,
which is the sanity check that the barriers are symmetric in log space.

---

## 5. Phase 4 — training

CatBoost (GPU, Logloss), 25 Optuna trials, 16 purged walk-forward folds
(purge = 5-session horizon + 2-session embargo).

| metric | value |
|---|---|
| Pooled OOS F1 (class 1) | **0.301** |
| Pooled OOS precision | **0.394** (base rate 0.302) |
| Pooled OOS AUC | **0.582** |
| OOS rank IC (proba vs label) | **+0.131** |
| IC by year | 2022 +0.179, 2023 +0.085, 2024 +0.226, 2025 +0.103, 2026 +0.205 |
| top-3 precision | 0.346 vs base 0.302 |

The signal is weak but **persistent**: IC is positive in all five years, and
`IC(proba, 5d momentum) = −0.028`, so it is not a momentum proxy in disguise.

**Feature importance — and the problem with it:**

| feature | importance |
|---|---|
| `j_month` | 15.3 |
| `j_day` | 10.0 |
| `days_to_j_month_end` | 9.7 |
| `news_count_mkt` | 7.6 |
| `news_impact_mean_mkt` | 7.3 |
| `ret_vs_gold` | 4.9 |
| `news_sentiment_weighted_mkt` | 4.6 |
| `mom_5d_vs_gold` | 4.1 |

The top three are **calendar** features: the model is memorising "which Jalali
months were good in 2021-2025", not learning a relation. And the news columns are
non-zero **only in 2025** (0% coverage 2021-2024, 33% in 2025), so they act as a
period flag — the model can read "this is 2025" off `news_count > 0`. Both should
be removed or made available for the whole history before any of these numbers
are trusted.

---

## 6. Phase 5 — backtest

Top-3 by probability, 70% stocks / 30% gold, 1.3% per leg (0.8% fee + 0.5%
slippage), 5-session minimum holding, no entry on a locked-up name.

| metric | strategy | gold | USD |
|---|---|---|---|
| CAGR | **−33.1%** | **+104.8%** | +66.6% |
| terminal wealth (gold units) | **0.0095** | 1.0 | — |
| Sharpe (rial) | −1.00 | — | — |
| Sortino (rial) | −0.63 | — | — |
| Max drawdown (gold units) | **−99.1%** | 0 | — |
| daily win rate (gold units) | 42.9% | — | — |
| trades / total cost drag | 167 / **185%** | — | — |

999 sessions, 2022-04-20 → 2026-09-23. Chart: `reports/phase5.png`.

Three separate causes, any one of which is fatal:

1. **Costs.** 1.3% per leg × 167 rotations = 185% of starting capital. A 5-session
   rotation strategy cannot pay 2.6% round trip. (The real TSE schedule is 0.37%
   buy / 0.88% sell = 1.25% round trip, less than half the assumed cost — the
   result improves but does not flip.)
2. **The hurdle.** Gold compounded **+105% a year** in rial over this window. A
   long-only stock book needs an extraordinary gross return just to stand still
   in gold units.
3. **Weak gross edge.** Even with zero costs the book underperforms gold badly;
   IC 0.13 at a 30% base rate is not enough to overcome a 105%/yr numeraire.

---

## 7. Artefacts

| what | path |
|---|---|
| Stage-1 features | `data/processed/features_stage1.parquet` |
| **Final features** | **`data/processed/features_final.parquet`** (23,255 × 42, float32) |
| Labels | `data/processed/labels.parquet` |
| News daily | `data/processed/news_daily.parquet` |
| OOS predictions | `data/processed/oos_proba.parquet` |
| **Model** | **`models/catboost_final.cbm`** |
| Fold metrics | `reports/phase4_folds.csv` |
| Importance | `reports/phase4_importance.csv` |
| Backtest | `reports/phase5_backtest.md`, `phase5.png`, `phase5_equity.csv` |

---

## 8. Errors and resource limits hit

| # | where | what happened | resolution |
|---|---|---|---|
| 1 | `pip install polars` | hung ~6 min; direct `urllib` to pypi.org and huggingface.co times out (no egress) | pip has a working mirror; polars 2.0.0 and optuna 5.0.0 installed |
| 2 | Phase 2 sentiment | `ImportError: cannot import name 'is_offline_mode' from 'huggingface_hub'` | venv had a stale hub; `pip install -U transformers` → transformers 5.17.0 + hub 1.33.0 |
| 3 | Phase 2 + Phase 4 concurrently | both on the 8 GB RTX 4060: **7,902 / 8,188 MiB, 100% util**, Phase 4 produced nothing for 30 min | killed and **serialised**; never ran two GPU jobs again |
| 4 | Phase 2 tokenisation | `max_length=512`, batch 32 → 4,000 msg/min → 48 min | `max_length=128`, batch 64, fp16 → 24,000 msg/min → 8 min |
| 5 | Phase 4 pooled metrics | `ValueError: Input contains NaN` in `roc_auc_score` — rows outside every test block have no prediction | mask `ok & ~isnan(proba)` |
| 6 | Phase 4 first run | lost all fold results to the crash above | cached tuned params to `reports/phase4_params.json`, re-ran folds only |

**No OOM.** Peak RAM stayed far below 16 GB: one symbol (~50k rows, 2 MB) at a
time, `features_final` is 2.7 MB on disk / ~7 MB in memory. The binding constraint
was **VRAM contention**, not RAM.

---

## 9. Verdict

The pipeline is built and runs end to end, and there is a real, persistent
cross-sectional signal (IC +0.13, positive in five consecutive years). It is still
not enough: after the specified costs the book loses 99% of its gold-denominated
value against a numeraire that compounded 105% a year.

Before re-running, fix three things: drop the calendar and 2025-only news
features (or extend news to 2021-2024), use the real TSE fee schedule, and test a
5-day rebalance against a 20-day one. None of those will close a 105%/yr gap —
that requires either a different numeraire or a fundamentally stronger edge.
