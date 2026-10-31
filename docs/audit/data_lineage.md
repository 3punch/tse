# Audit — Data Lineage

Trace from raw bytes → features → target → split → model → backtest → report.

## 1. Raw sources (origin of truth)

| Source | Path | Shape | Notes |
|---|---|---|---|
| 5-min OHLCV bars | `final_5min/` | per-symbol | Primary price bars for Phase 8 resample |
| Phase 8 daily dataset | `.cache/phase8/dataset_1d.parquet` | 21,072×39, 20 sym, 2021-05-02→2026-09-22 | **Sole input to Phase 14** |
| News (Telegram) | `telegram-history/2025/12/*/*.parquet` | 733,608 rows ingested | Persian; window 2025-01-01→2025-12-31 |
| Gold / USD proxies | `.cache/phase12/gold_real.csv`, `usd_real.csv` | 1,954 / 2,103 rows | price proxies — NOT a NAV |
| L2 order book | `.cache/phase16/raw_l2/*.parquet` | 62/65 cells | pilot only |
| Trade tape | `.cache/phase16/raw_tape/*.parquet` | 61/65 cells | pilot only |

## 2. 5-min → daily (Phase 8)

- `src/data_processing/phase8_dataset.py`: `load_5m()` → `to_daily()` → `add_microstructure()`.
- Technical indicators via `base.compute_technical_indicators_per_symbol` (`rsi_14`, `macd_hist`, `bb_*`, `dist_sma_*`, …). Microstructure **proxies** labelled honestly: `ob_imbalance`, `buyer_power_ratio`, `corwin_schultz_spread`, `amihud_illiq_20` (stats lists `unavailable: order_book_depth, limit_queue, true_buyer_seller_counts`).

## 3. Target construction (look-ahead check)

- Daily targets in dataset: `target_return`, `target_direction` (forward direction/return over the next bar). Constructed with forward `shift(-h)` — **correct for a label** (uses future only in `y`, never in features).
- 5-min baseline target (`baseline_stock_only.py:189-191`): `next_close = close.shift(-1)`, `target_return=(next-close)/close` — next-candle, also label-only.
- Swing labels (`phase11_swing.py:148-152`): `fwd_h = h.shift(-1).rolling(H).max().shift(1-H)` etc. — forward MFE/MAE, label-only.

**Conclusion on targets:** No feature uses future information. Targets are forward-looking by design and confined to `y`.

## 4. Split (temporal, not random)

- Phase 8 (`split_frame`, L219-228): `TRAIN ≤ 2024-06-30`, `VALID = 2024-07-01..2024-12-31`, `TEST = 2025` ; rows after `TEST_END=2025-12-31` are **dropped** ("never leak into 2026"). Chronological — **no random split**.
- Phase 14 (`wf_scores`, `phase14_trackA_xsec.py:24-62`): expanding window per year Y — train = {Y-2, Y-1}, test = {Y}. Ranker labels are per-date causal ranks.
- Phase 10 (`year_split`, L217-224): expanding train + `valid_months` purge + test year. Chronological.

## 5. Model → backtest (Phase 14) — METHODOLOGY RISK

- Model scores are produced causually (predict on test year only). `rank_ic` compares pred@t vs fwd@t→t+h — causal.
- **However**, the equity path re-uses forward returns inside the simulator:
  - `phase14_trackA_xsec.py:77` `fwd = px.pct_change(5).shift(-5)`
  - `phase14_trackD_flow.py:40` same pattern
  - `topk_backtest` (`phase14_common.py:83-101`) reads `seg = fwd_ret.loc[d0:].iloc[1:hold+1]` and averages `seg*w`.
- Risk: `fwd` is already a 5-day-forward return aligned at `d0`; slicing `.iloc[1:hold+1]` of that series and averaging mixes overlapping forward windows rather than simulating daily compounding of the held basket. This can inflate/deflate equity vs a strict day-by-day mark-to-market. **Requires trade-level audit** (Phase 14's own report flags "accounting — VERIFY").

## 6. Costs & reporting

- `turnover_cost` (`phase14_common.py:55-56`) applies `FEES[leg]+SLIP[leg]` on every rebalance turnover; TSE = 60bps + 20bps slip baseline. A cost sweep (0–400bps) is emitted (`cost_sensitivity_report`).
- Final numbers live in `docs/phase14/post_battery_results.csv` and per-track `.cache/phase14/track*/metrics*.json`.

## 7. News alignment (look-ahead check)

- `aggregate_news_5min` (`news_integration.py:759-773`): `bucket_start = ts.dt.ceil(5min)` — a bar labelled `t` consumes news published **at or before** `t`. DuckDB join enforces `date_diff('minute', last_news_ts, ts) >= 0` (forward-fill capped). **No look-ahead by design.**
- Weakness: category↔symbol mapping only **14.6%** matched (`news_integration_stats.json: match_ratio`); 85% of news does not attach to the 6 traded sectors. Sentiment feature is sparse for most symbols.

## 8. Lineage gaps / red flags

1. Phase 16 masks file (`coverage_masks.json`) referenced by the report writer is **absent** from `.cache/phase16/` — the report section would render "(no masks file)".
2. Gold/USD are **not NAV** — any "NAV arbitrage" framing is unsupported by the cached data.
3. News sentiment is 2025-only while the model dataset spans 2021–2026 → most training years have **no news feature**.
