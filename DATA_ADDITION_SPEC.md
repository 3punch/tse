# DATA ADDITION SPEC (2026-10-17) - target: the builder AI of the TSE 5-min project.
# All numbers below were measured by direct parquet reads, not guessed.

## Dataset A - 5-minute stock candles: final_5min/
# Path: tse_project/final_5min/ (code ref: config_5m.FIVE_MIN_DIR).
# Size: 20 files, ~18.8 MB, TOTAL 951,915 rows.
# Per-file rows: bepasa(44857), tapico(50015), khodro(48062), shabandar(48935),
# shotran(50853), shasta(50885), shepna(52060), fares(48924), femeli(50647),
# foulad(48898), maroun(34736), meidco(41108, starts 2021-07-07), vamid(44022),
# webmelat(50275), vaghadir(51714), pars(46403), parsan(50237), kechad(49216),
# kegal(48757), kegoher(41311). File stem == Symbol column value (Persian ticker).
# Overall range 2021-03-27 .. 2026-09-23. Foulad: 1313 unique trading days.
# Schema (identical in all 20 files): DateTime=datetime64[ns] tz-naive (Tehran wall clock),
# Open/High/Low/Close/Volume/TradeCount=int64 raw price units, Symbol=Persian string.
# Behavior: main session 09:00-12:00 + 06:xx pre-open bars with Volume=0, TradeCount=1;
# zero nulls; read via pyarrow; cleaned by _clean_stock_df (drop Close<=0,
# clip >50pct single-bar shocks, up/down price-limit tags).
# New data for one symbol = one file {symbol}.parquet with the same 8 columns.
## Dataset B - Telegram news archive: telegram-history.tar.zst
# Archive: telegram-history.tar.zst = 1536350152 bytes (~1.43 GiB), zstd-compressed tar.
# sha256 (telegram-history.tar.zst.sha256): cf5168be5f996e32ce7fccaeed6da1205ef2d5453434d259e52fc1d1f95d2cd6.
# Extracted: ~257.5 MB in 12251 parquet files at telegram-history/YYYY/MM/DD/<channel>.parquet.
# Coverage is DISCONTINUOUS: only 2016-06/07/08 (1369 files) and 2025-01..12 (10882 files).
# GAP: nothing from 2016-09 to 2024-12. Message range 2016-06-07T07:11:42Z .. 2025-12-24T20:01:58Z.
# Volume: ~934k messages est. (mean 76.25/file on a 40-file sample; pipeline read 733608 rows in 2025 window).
# 33 channels: akharinkhabar, akhbarefori, bbcpersian, boltann, dw_farsi, eco_ehsan,
# enigma_investing, entekhab_ir, entekhabtv_channel, Eslahatnews, euronewspe, farsivoa,
# FardaNews, Farsna, feghtesad, feghtesadradio, iliaen, IranIntlTV, IRanBidar,
# khabaronline_ir, Khabar_Fouri, mamlekate, Mehrnews, MyAsriran, presstv, radiofarda,
# rfi_fa, sepehrazadi, tasnimnews, tsepress, twitter_bourse, VahidHeadline, VahidOnline.
# Schema (identical in all 12251 files, 13 cols): message_id=int64 (dedupe key with channel_name),
# channel_name=string, bias in {state, west, independent, market, diaspora},
# timestamp=datetime64[us, UTC] tz-aware (event truth; convert to Asia/Tehran then naive for joins),
# text=Persian string (drop empties), views/forwards=int64 (sentiment weights via clip(lower=1)),
# reply_to_message_id/grouped_id=float64 NaN-able, edit_date=UTC NaT-able, has_media=bool,
# media_type=nullable (e.g. photo), fetched_at=UTC crawl date Sep-2026 (NEVER a feature = lookahead).
# Extract streaming + idempotent (tar --use-compress-program=unzstd -xf or zstandard+tarfile).

## Current project wiring (where the new capability must plug in)
# config_5m.py: FIVE_MIN_DIR=REPO_ROOT/final_5min; NEWS_SENTIMENT=.cache/news_sentiment_scored.parquet;
# GOLD_CSV/USD_CSV=.cache/phase12/{gold,usd}_real.csv (gold daily 2018-06-09..2026-10-04, 1954 rows;
# usd daily 2021-01-01..2026-10-04, 2103 rows; cols date,close).
# news_integration.py (reference): model hooshvarelab/bert-fa-base-uncased-sentiment-digikala,
# score=P(recommended)-P(not_recommended) in [-1,+1]; 20-symbol to 6-sector map
# (khodro->Khodro; webmelat,vamid->Bank; bepasa->Bimeh; shepna,shotran,shabandar,shasta,pars,
# parsan,maroun,fares,tapico->Petrochemic; femeli,foulad,kechad,kegal,kegoher,meidco,
# vaghadir->Felez; Daru sector has no symbol). Only ~14.6pct of news matches a sector
# (104989 of 718848), mean polarity +0.19.
# Intermediate: .cache/news_sentiment_scored.parquet, 119262 rows, cols
# (ts_tehran, category, sentiment[float32], views, forwards, channel_name, message_id, bias, text_hash).
# data_preprocessing.py: load_sentiment_scored renames ts_tehran->ts and strips tz;
# sentiment_to_5min maps it as-of/causal (news <= t only) to 4 cols
# (news_sentiment_mean, news_article_count, news_minutes_since, news_is_fresh) on the union
# calendar (~60k bars); missing sentiment file means zero news.
# Legacy merge merged_stock_news_5m.parquet: 24 cols (ts, symbol, category, OHLCV+TradeCount,
# news_is_fresh, minutes_since_news, last_news_ts, 9 news_sentiment_* cols,
# news_positive/negative_ratio, news_channel_count, news_article_count),
# 174258 rows over 2025-01-01..2025-12-31.
# Entry: main_5m.py (dp.load_all -> features -> model -> backtest). Never hardcode years/symbols.
## Requested add-data feature - task for the builder
# Goal: the non-dev owner adds (a) new/updated symbol candle files and (b) new Telegram
# archives (tar.zst or folder, incl. filling the 2016-09..2024-12 gap) WITHOUT editing code.
# 1) Interface: single script e.g. python src/trading_5m/manage_data.py <add-stocks|add-news>
# --input <path> [--dry-run]; dry-run only validates + reports.
# 2) Stock validation: 8 cols + dtypes; DateTime sorted, no dupes; Close>0;
# High>=Low and High>=Close>=Low; Symbol==filename stem; report new/overlapping candles;
# merge with dedupe on DateTime (new wins) + sort.
# 3) News validation: 13 cols + tz-aware timestamp; normalize UTC->Asia/Tehran->naive;
# drop empty text; dedupe on (channel_name,message_id) + text_hash; per-channel/per-month report.
# 4) Incremental rebuild: score sentiment for NEW items only (do not invalidate the
# fingerprint cache); rebuild news_sentiment_scored.parquet and merged_stock_news_5m.parquet
# with the same model/lexicon/formula; register any new symbol/sector in SYMBOL_CATEGORY_MAP/CATEGORIES.
# 5) No lookahead: never use fetched_at/future edit_date; as-of join (news <= t) + unit test.
# 6) Safety: auto backups (.cache/backup_YYYYMMDD/), JSON summary log
# (input/accepted/rejected/new ranges), nonzero exit on validation failure.
# 7) Tests (pytest): synthetic symbol passes load_all_stocks; synthetic message visible in
# news_minutes_since; corrupt file (missing col / naive tz / negative Close) rejected.
# Acceptance: re-ingesting the current folders is idempotent and main_5m.py --mode auto
# reproduces prior outputs; then a sample new symbol + new news month show in data[meta]
# and in the merged output.
#
## Copy-paste PROMPT for the builder AI
# Add an add-data capability so the owner can ingest two datasets without editing code.
# Dataset A (stocks): final_5min/, 20 files {Symbol}.parquet, 951915 rows, identical 8-col schema
# (DateTime tz-naive Tehran wall-time, O/H/L/C/Volume/TradeCount int64 raw units, Symbol==stem),
# range 2021-03-27..2026-09-23, session 09:00-12:00 + 06:xx pre-open bars (V=0,TC=1), zero nulls.
# Dataset B (news): telegram-history.tar.zst (1536350152 bytes, sha256 cf5168be..1f95d2cd6, zstd tar;
# ~257.5MB / 12251 files at telegram-history/YYYY/MM/DD/<channel>.parquet; only 2016-06..08 w/1369
# files and 2025-01..12 w/10882 files, gap 2016-09..2024-12; ~934k msgs; 33 channels; identical 13-col
# schema with tz-aware UTC timestamp as truth, 5-value bias, views/forwards weights,
# fetched_at Sep-2026 never a feature). Wire into config_5m.FIVE_MIN_DIR,
# .cache/news_sentiment_scored.parquet cols
# (ts_tehran,category,sentiment float32,views,forwards,channel_name,message_id,bias,text_hash) via
# news_integration.py (model hooshvarelab/bert-fa-base-uncased-sentiment-digikala,
# score=P(rec)-P(not), 20-symbol to 6-sector map, ~14.6pct match), consumed as-of by
# sentiment_to_5min, entry main_5m.py. Build manage_data.py add-stocks|add-news --input --dry-run
# with strict validation, Tehran-tz norm, dedupe on DateTime/(channel,message_id)+text_hash,
# incremental rescoring, rebuild scored+merged, auto backups, JSON log, nonzero exit, pytest incl.
# no-lookahead test. Accept: re-ingest is idempotent, main_5m.py --mode auto reproduces outputs;
# new symbol+month appear in meta and merged output.