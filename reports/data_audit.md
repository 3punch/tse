# Data audit (reports/data_audit.md)

Generated: 2026-10-19T16:58:38.498762+00:00
Config: seed=42, band_pct_default=0.05, min_symbols_for_trading_day=0.5

## 1. Coverage
- بپاس: 2025-01-01 .. 2025-12-31, 232 sessions, 15 halted (6.5%)
- تاپیکو: 2025-01-01 .. 2025-12-31, 232 sessions, 5 halted (2.2%)
- خودرو: 2025-01-01 .. 2025-12-31, 232 sessions, 54 halted (23.3%)
- شبندر: 2025-01-01 .. 2025-12-31, 232 sessions, 32 halted (13.8%)
- شتران: 2025-01-01 .. 2025-12-31, 232 sessions, 9 halted (3.9%)
- شستا: 2025-01-01 .. 2025-12-31, 232 sessions, 2 halted (0.9%)
- شپنا: 2025-01-01 .. 2025-12-31, 232 sessions, 7 halted (3.0%)
- فارس: 2025-01-01 .. 2025-12-31, 232 sessions, 10 halted (4.3%)
- فملی: 2025-01-01 .. 2025-12-31, 232 sessions, 25 halted (10.8%)
- فولاد: 2025-01-01 .. 2025-12-31, 232 sessions, 11 halted (4.7%)
- مارون: 2025-02-03 .. 2025-12-31, 211 sessions, 9 halted (4.3%)
- میدکو: 2025-01-01 .. 2025-12-31, 232 sessions, 14 halted (6.0%)
- وامید: 2025-01-01 .. 2025-12-31, 232 sessions, 13 halted (5.6%)
- وبملت: 2025-01-01 .. 2025-12-31, 232 sessions, 15 halted (6.5%)
- وغدیر: 2025-01-01 .. 2025-12-31, 232 sessions, 2 halted (0.9%)
- پارس: 2025-02-02 .. 2025-12-31, 212 sessions, 6 halted (2.8%)
- پارسان: 2025-01-01 .. 2025-12-31, 232 sessions, 10 halted (4.3%)
- کچاد: 2025-01-01 .. 2025-12-31, 232 sessions, 19 halted (8.2%)
- کگل: 2025-01-01 .. 2025-12-31, 232 sessions, 28 halted (12.1%)
- کگهر: 2025-01-01 .. 2025-12-31, 232 sessions, 23 halted (9.9%)

## 2. Calendar
- trading sessions: 232; silent dates: 133 (of which Sat-Wed: 29 -> missing data or closure, do not guess which)
  examples: ['2025-01-14', '2025-01-28', '2025-02-08', '2025-02-10', '2025-02-12']
- trading on Thu/Fri: 0 (OK)
- TAL phase present on 8 sessions
- open-hour distribution (Tehran): 08h:232

## 3. Time zones
- all *_ts_utc columns are tz-aware UTC (G2); naive raw input would have been rejected by the adapter (G13)
- bars outside session hours: 0

## 4. Prices
- OHLC inconsistencies: 0
- zero/negative prices: 0
- bars outside [lo, hi]: 15650 (9.31%); overshoot median 0.10%, p99 20.71%, max 83.49% -> ACCEPTED as reference-price approximation (source carries no published max/min; band 5%, reference vwap); a residual above 1% would be a real anomaly -> ask the human
  ref_price null share 0.000% on those rows
- suspected ex-dates (gap > band + tick): 37 -> confirm against a dividend calendar (12.12)
  by reason: {'reopening_gap': 35, 'ex_date': 2}; adjusting all of them keeps the adjusted return inside the band (a TSE reopening cannot legally gap more than the band, so a bigger gap is a corporate action or a data error)
  - مارون 2025-07-28: gap 112,612 (threshold 8,351), reopening_gap, adj_factor 1.0000
  - پارسان 2025-01-12: gap 9,280 (threshold 3,754), reopening_gap, adj_factor 1.0000
  - وامید 2025-12-09: gap 8,478 (threshold 715), reopening_gap, adj_factor 1.0000
  - شبندر 2025-11-22: gap 7,932 (threshold 633), reopening_gap, adj_factor 1.0000
  - کگهر 2025-05-17: gap 3,974 (threshold 703), reopening_gap, adj_factor 0.7756
  - خودرو 2025-04-22: gap 3,244 (threshold 195), reopening_gap, adj_factor 0.7377
  examples: [{'symbol': 'بپاس', 'session_date': datetime.date(2025, 6, 29), 'gap_abs': 343.10009765625, 'threshold': 296.86301269531253, 'suspect_ex': True, 'reason': 'reopening_gap', 'adj_factor': 0.7456496953964233}, {'symbol': 'بپاس', 'session_date': datetime.date(2025, 11, 4), 'gap_abs': 1909.8583984375, 'threshold': 385.4385986328125, 'suspect_ex': True, 'reason': 'reopening_gap', 'adj_factor': 1.0}, {'symbol': 'تاپیکو', 'session_date': datetime.date(2025, 9, 23), 'gap_abs': 2312.623046875, 'threshold': 845.6363281250001, 'suspect_ex': True, 'reason': 'reopening_gap', 'adj_factor': 1.0}, {'symbol': 'خودرو', 'session_date': datetime.date(2025, 4, 22), 'gap_abs': 3243.814697265625, 'threshold': 194.535888671875, 'suspect_ex': True, 'reason': 'reopening_gap', 'adj_factor': 0.7377094030380249}, {'symbol': 'خودرو', 'session_date': datetime.date(2025, 7, 30), 'gap_abs': 150.25018310546875, 'threshold': 29.64193115234375, 'suspect_ex': True, 'reason': 'reopening_gap', 'adj_factor': 1.0}]

## 5. Volume, value, trade count
- zero-volume bar share: 0.07%
- trade_count == 0 with volume > 0: 0

## 6. Locks
- pinned-bar share: 20.39%
- lock-day frequency per symbol: {'بپاس': 16, 'تاپیکو': 19, 'خودرو': 13, 'شبندر': 11, 'شتران': 18, 'شستا': 15, 'شپنا': 19, 'فارس': 19, 'فملی': 21, 'فولاد': 18, 'مارون': 5, 'میدکو': 8, 'وامید': 5, 'وبملت': 19, 'وغدیر': 20, 'پارس': 9, 'پارسان': 15, 'کچاد': 15, 'کگل': 12, 'کگهر': 3}

## 7. Halts and closures
- halted (symbol, session) rows: 309
  examples: [{'symbol': 'بپاس', 'session_date': datetime.date(2025, 3, 4)}, {'symbol': 'بپاس', 'session_date': datetime.date(2025, 3, 5)}, {'symbol': 'بپاس', 'session_date': datetime.date(2025, 3, 8)}, {'symbol': 'بپاس', 'session_date': datetime.date(2025, 6, 9)}, {'symbol': 'بپاس', 'session_date': datetime.date(2025, 6, 10)}]

## 8-12. Indices, macro, Telegram, universe, corporate actions
- session envelope guard: 6202 zero-volume rows outside [preopen, TAL end] dropped (§12.3)
- index_bars_5m is a PROXY: equal-weight basket of the universe stocks (no index source configured). Do not use as the market index; only as a relative benchmark.
- Telegram: pending extraction and schema confirmation (section 12.10 deferred).

## 9. Macro (gold / USD)
- rows 2,701; inside the session span 365; duplicate dates 0
- gold_irr: 232 obs, 2025-01-01 .. 2025-12-31, first 142,202 last 382,600, x2.691, max day-over-day ratio 1.100, min 0.909
- usd_irr: 365 obs, 2025-01-01 .. 2025-12-31, first 817,500 last 1,349,500, x1.651, max day-over-day ratio 1.144, min 0.910
- unit breaks (ratio > 5 or < 0.2): 0 (OK)
- gold observations vs 232 trading sessions: 232 (100.0%)
- corr(d ln gold, d ln USD) at lag -1/0/+1: -1: -0.07, +0: 0.75, +1: 0.11
- **OPEN**: absolute units of the two series are not confirmed (levels do not match rial gram or coin quotes). Gold-relative returns are unit-invariant, but do not quote levels in rial until the owner confirms the unit and the vehicle (G13).

## 13. Size
- bars_5m: 168,056 rows, 42.6 MB in memory
- sessions: 365 rows, 0.1 MB in memory
- symbol_days: 4,599 rows, 1.0 MB in memory

## Warnings
- indices_5m not configured: built the equal_weight basket proxy from the 20 stocks (NOT the market index).
- telegram input present but read_telegram awaits human answers (G13, docs/DATA_NOTES.md): tg_events skipped.
