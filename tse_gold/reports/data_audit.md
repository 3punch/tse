# Data audit (P0.4, closed)

Source: `tsegold data` (i.e. `make data`) on the 20 per-symbol files in `../final_5min/`, plus
`../data/raw/iran_market_daily.parquet` (gold vehicles + USD, daily, rial). Outputs are in
`data/interim/` with `.manifest.json` files. Assumption IDs refer to [assumptions.yaml](../assumptions.yaml).

This run applies the owner decisions of 2026-10-22 (OWNER_QUESTIONS Q1–Q7). Settled items from
[DATA_NOTES.md](../docs/DATA_NOTES.md) are not re-asked: bar timestamps are Asia/Tehran local; the
legacy `news_*` / Telegram sentiment columns are ignored; traded prints outside the session window are
quarantined, not dropped.

## Gate status

- Synthetic tests: `tests/test_data_preprocessing.py` (18 tests, incl. 2 new `corporate_action_suspect`
  tests) and `tests/test_calendar_p03.py` (10 tests). All pass and run before the real-data run.
- Full suite: **93 passed**. `ruff check src tests` clean.
- Real-data run: succeeded. Every output table passed `validate_table`. No Polars, time-zone or cast failures.

## Outputs

| Table | Rows | Notes |
|---|---|---|
| bars_5m | 915,070 | Traded bars 09:00–13:00 Tehran, UTC bar end |
| sessions | 1,435 | 1,247 trading + 9 thin + 179 `missing_or_closed` |
| symbol_days | 24,940 | 20 symbols × trading sessions (dense grid) |
| macro_daily | 1,397 | Dates where both the coin series and USD exist (2021-10-21 → 2026-10-18) |
| quarantine_bars | 927 | Traded prints outside 09:00–13:00, persisted not dropped |

Sessions cover 2021-03-27 to 2026-09-23. Macro begins 2021-10-21 (the market_daily file starts later than
the stock bars; earlier sessions have no gold/USD and are left null, never back-filled).

## Raw bar accounting

| Item | Count |
|---|---|
| Raw rows | 951,915 |
| Zero-volume prints dropped | 33,097 |
| Traded bars outside 09:00–13:00 (→ quarantine_bars.parquet) | 927 |
| Traded bars on non-trading days dropped | 2,821 |

## Quarantine summary (owner decision)

- `data/interim/quarantine_bars.parquet` (927 rows, manifest included). One reason:
  `traded_outside_session_window` (every row).
- Columns: symbol, dt_local, session_date, bar_time_local, OHLC, volume, trade_count, quarantine_reason.
- These are the ~4,000 late prints noted in DATA_NOTES minus the ones that fall on thin/non-trading days;
  they are retained for review instead of being silently dropped (G13).

## Q1 — Corporate actions and the 22 gaps (RESOLVED, not blocked)

Decision applied: **no corporate-action calendar or adjusted series exists.** First checked whether the
bar files carry published reference or max/min allowed-price columns — they do **not** (columns are exactly
`DateTime, Open, High, Low, Close, Volume, TradeCount, Symbol`). So the "otherwise" branch applies:
`adj_factor = 1` everywhere (no adjustment) and each flagged gap is left **unclassified** and marked
`corporate_action_suspect = true`.

Two gap references are now distinguished:

- **Strict (`is_extreme_gap`)**: reference = the adjacent previous session's close, null when that session
  did not trade. On real data this flags **0** sessions (as the earlier P0.3 run found). Kept unchanged.
- **Forward-filled (`corporate_action_suspect`)**: reference = the last *traded* close carried across
  halts/closures. This reproduces the **22 gaps** from the owner's earlier message exactly.

This reconciles withdrawn claim W1: the 22 gaps are real, but every one sits behind a trading suspension,
so the strict reference is null there and the strict rule cannot see them. The forward-filled reference does.

**Classification of the 22 suspect sessions:**

- Direction: all 22 are **downward** reopenings (`gap_ratio_ffill` 0.016–0.579).
- Versus band: **0 inside band, 22 outside / band-unavailable.** On every suspect row the strict
  `ref_price` is null (the prior session did not trade), so no reconstructed `[lo,hi]` exists — the move
  cannot be "inside the ±3% band" by construction. All 22 are far outside any plausible band anyway.
- Versus halt / date gap: **all 22 follow a 7–89 calendar-day trading gap** (the symbol was suspended for
  multiple sessions and reopened lower) — the classic capital-increase / rights-issue reopening pattern.

Handling: `adj_factor = 1` (no adjustment, no calendar to justify one); the suspect session and the next
session are set `label_excluded = true` (44 rows total). P1.2 will exclude suspect days from RV and return
features; P1.3 will null any label whose entry or exit window contains one (both read
`corporate_action_suspect` / `label_excluded`).

| symbol | session_date | prev traded | day gap | prev close | open | gap_ratio_ffill |
|---|---|---|---:|---:|---:|---:|
| بپاس | 2021-07-19 | 2021-07-11 | 8 | 101,381 | 53,240 | 0.525 |
| بپاس | 2022-07-20 | 2022-07-11 | 9 | 49,850 | 27,550 | 0.553 |
| خودرو | 2025-04-22 | 2025-03-16 | 37 | 3,862 | 620 | 0.161 |
| شبندر | 2021-08-30 | 2021-06-02 | 89 | 21,350 | 5,710 | 0.267 |
| شبندر | 2025-11-22 | 2025-10-20 | 33 | 12,600 | 4,686 | 0.372 |
| شتران | 2021-10-20 | 2021-10-06 | 14 | 11,620 | 4,690 | 0.404 |
| شستا | 2022-03-02 | 2021-12-29 | 63 | 10,970 | 900 | 0.082 |
| شپنا | 2021-11-22 | 2021-11-15 | 7 | 10,990 | 6,360 | 0.579 |
| فملی | 2021-12-06 | 2021-11-21 | 15 | 13,230 | 6,410 | 0.485 |
| فولاد | 2022-08-09 | 2022-07-31 | 9 | 11,350 | 5,470 | 0.482 |
| مارون | 2025-07-28 | 2025-07-14 | 14 | 166,450 | 55,150 | 0.331 |
| مارون | 2026-09-08 | 2026-08-25 | 14 | 57,900 | 19,510 | 0.337 |
| میدکو | 2022-06-12 | 2022-05-25 | 18 | 46,150 | 19,800 | 0.429 |
| وامید | 2025-12-09 | 2025-12-01 | 8 | 14,290 | 5,800 | 0.406 |
| وبملت | 2024-01-10 | 2023-12-26 | 15 | 4,780 | 2,501 | 0.523 |
| وبملت | 2025-08-05 | 2025-07-20 | 16 | 2,451 | 1,060 | 0.432 |
| وغدیر | 2024-09-09 | 2024-07-22 | 49 | 22,080 | 7,330 | 0.332 |
| پارس | 2022-05-17 | 2022-03-12 | 66 | 180,000 | 2,820 | 0.016 |
| پارسان | 2026-01-24 | 2025-12-22 | 33 | 85,590 | 30,700 | 0.359 |
| کچاد | 2022-02-28 | 2022-02-21 | 7 | 29,890 | 14,520 | 0.486 |
| کگل | 2022-02-28 | 2022-02-19 | 9 | 22,160 | 11,310 | 0.510 |
| کگهر | 2023-12-09 | 2023-11-28 | 11 | 50,100 | 18,060 | 0.360 |

Full gap_ratio_ffill distribution across all 23,229 compared rows: min 0.016, p01 0.955, p50 1.001,
p99 1.045, max 1.135. Only the 22 rows above breach the 0.6/1.6 thresholds.

### Shetaran (شتران) 2025-03-08 check

Clean. Around that date شتران trades every session with `gap_ratio_ffill` between 0.87 and 1.02
(2025-03-08 itself: prev close 2,591, open 2,556, ratio 0.986, 43 bars). Not flagged. The only شتران
suspect session in the whole sample is 2021-10-20 (post-suspension reopening). No action needed.

## Q2 — Gold / USD provenance (RESOLVED) and correlations

Chosen by provenance, not correlation. `assets.gold_vehicle = coin`, numeraire **G =
`coin_emami_irr_close`** from `iran_market_daily.parquet`. The series id is config-driven
(`assets.gold_series_id`); the second numeraire for the sensitivity run is
`assets.gold_series_id_alt = gold_18k_irr_close` (verified: `--set assets.gold_series_id=gold_18k_irr_close`
runs end-to-end → macro_daily 1,394 rows). `Ayar_etf.csv` is never used.

Coin half-spread: **0.5% placeholder** (`tse.fees.gold_coin_or_gram.half_spread = 0.005`); sweep points
0.25% and 1% (`--set tse.fees.gold_coin_or_gram.half_spread=0.0025|0.01`). **No bid/ask data exists for the
coin**, so the half-spread is an assumption, not a measurement.

| file | instrument | unit | venue | observation | first | last | real/synthetic |
|---|---|---|---|---|---|---|---|
| `data/raw/iran_market_daily.parquet` | Emami coin, Bahar coin, 18k & 24k gram gold, mesghal, USD, XAU ounce | rial (USD col = rial/USD; ounce = USD) | Iran domestic (coin/gold bazaar) + FX | daily, stamped 03:30 UTC / 00:00 Tehran | 2021-10-21 | 2026-10-18 | **real** |
| `data/raw/gold_dollar_5m.parquet` | global gold (XAU/USD) + USD/toman | USD and toman | global + Iran FX | 5-minute | 2021-10-20 | 2026-10-19 | **real** (features only) |
| `data/raw/gold_usd_5m.parquet` | global gold (XAU/USD) only | USD | global | 5-minute | 2021-10-20 | 2026-10-19 | **real** (subset of the above) |
| `.cache/phase12/Ayar_etf.csv` | — | — | — | daily | 2022-01-03 | 2023-12-29 | **synthetic** (flat ~100.0; never use) |
| `.cache/phase12/gold_real.csv` | gold (old project) | rial | — | daily | 2018-06-09 | 2026-10-04 | legacy cache, synthetic rebase (flat 10,000 run); not used |
| `../data/raw/gold_daily.csv` | gold (old benchmark) | rial | unknown clock | daily | 2018-06-09 | 2026-10-04 | real but superseded (different clock, see below) |

Non-null counts in `iran_market_daily.parquet`: coin_emami 1,427; coin_bahar 1,425; gold_18k 1,417;
gold_24k 1,417; mesghal 1,421; usd_irr 1,401; gold_ounce_usd 1,328.

**Correlations (log returns, lags −1/0/+1), coin_emami as G:**

| pair | daily −1 | daily 0 | daily +1 | weekly −1 | weekly 0 | weekly +1 |
|---|---:|---:|---:|---:|---:|---:|
| coin vs gold_18k (both domestic) | 0.051 | **0.837** | 0.085 | 0.000 | **0.926** | −0.103 |
| coin vs global gold (ounce×usd) | 0.070 | **0.616** | −0.024 | 0.158 | **0.706** | −0.094 |
| coin vs OLD gold_daily.csv | 0.343 | **0.566** | −0.016 | 0.050 | **0.834** | −0.054 |

Interpretation (owner's rule): the OLD `gold_daily.csv` looks weak daily (0.57, and the earlier 0.16 figure
was against the intraday series) but agrees weekly (0.83). That is a **clock/definition difference, not an
error** — consistent with choosing the domestic coin series on provenance. Domestic coin vs domestic 18k
gram gold agree tightly (0.84 daily, 0.93 weekly), as expected for two domestic gold instruments.

Unit sanity: coin max 2.719e9 rial ≈ USD 1,000 at the 2026 USD/rial rate — consistent, rial confirmed.

## Q3 — Market index

Equal-weight index only (`data/interim/index_bars_5m.parquet`, unchanged). **No value-weighted (total)
index**; not needed for M0. Marked as a **proxy** here and wherever baselines use it (A3).

## Q4–Q7 (by rule)

- **Q4 traded value**: no value column; `value = volume × (H+L+C)/3`, `value_is_approx = true` on every bar.
- **Q5 allowed prices**: none published; `[lo,hi]` reconstructed from the prior close × (1 ± band),
  `limit_is_reconstructed = true`. Band = 0.03 (single wildcard override row matched every row; the 0.05
  fallback was never used, `band_default_used_rows = 0`).
- **Q6 universe**: the 20 symbols in `configs/universe.yaml` (the file symbols). Survivorship caveat: these
  were liquid names at the end of the sample; `in_universe` is listing-age only and the BLUEPRINT §12
  liquidity filter is deferred, so early-sample survivorship is possible. Documented, not corrected.
- **Q7 Telegram sentiment**: provenance unknown; unusable until P1.1 resolves it. No sentiment column created.

## Reference prices, limits, ticks, listing, halts

- Reference = previous trading session's last traded close; null if that session had no traded bars.
  `ref_price_unknown_rows` (null ref on a listed row): 1,698. Those rows keep null limits and are excluded
  from limit-dependent features/labels (A13).
- Ticks inferred as the gcd of traded closes (`tick_is_inferred = true`, all symbols): tick 10 for تاپیکو,
  فارس, وغدیر, پارسان; tick 1 for the other 16. Needs owner confirmation (A11).
- Listing date proxied by each symbol's first traded session (`listing_date_is_proxied = true`, A12).
- Halted rows (listed, zero traded bars) and `available_at_utc` = TAL end if TAL bars exist else session
  close. No forward fill.

## Macro (coin numeraire)

- Raw market_daily rows 1,777. Kept where both the coin series and USD exist: 1,397. `unit_ok` true on all
  kept rows; no day-over-day ratio break (>5 or <0.2). No gold flat run ≥ 6.
- `gold_fund_price` / `gold_fund_nav` null (coin vehicle; no fund NAV). `available_at_utc` = 08:30 Tehran on
  the next Saturday–Wednesday (holidays not modelled; conservative).

## Thin trading days (A14, unchanged)

9 dates, 2,821 in-window bars dropped, `is_trading_day = false`, `status = ok`:
2026-05-19, 2026-05-20, 2026-05-23, 2026-09-15, 2026-09-19, 2026-09-20, 2026-09-21, 2026-09-22, 2026-09-23.

## Closed weekdays (A10, unchanged)

179 Saturday–Wednesday dates with no traded bars → `missing_or_closed`, `closure_reason = unclassified`.
No bars imputed. One long closed interval (~2,039 h, 2026-02-28 → 2026-05-24) remains unclassified.

## Fixed conventions

- `adj_factor = 1.0` everywhere (A1: no corporate-action calendar; suspect gaps left unclassified).
- `value_is_approx = true` on every bar (A4).
- `index_bars_5m` not rebuilt; existing equal-weight file unchanged, treated as a proxy (A3).
