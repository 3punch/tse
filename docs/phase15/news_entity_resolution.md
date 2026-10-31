# Track D — News entity resolution (diagnosis + design, NO sentiment yet)

## Why mapping is weak (measured)

119,262 Telegram rows (2025-01-01..2025-12-31 ONLY — single year):
`category` is SECTOR (Daru/Petrochemic/Bank/Khodro/Felez/Bimeh), not symbol.
21 channels (khabaronline/akhbarefori/MyAsriran/Mehrnews...). NO symbol,
NO company-name, NO text column (only `text_hash`) in the scored parquet.
So: sector-level sentiment only + one-year window + no message text =
unmappable to 20 tickers. Sentiment scoring was premature.

## Pipeline design

1. RECOVER TEXT: re-crawl via text_hash->channel/message_id, or re-scrape
   channel archives; store raw text (separate table, hash-joined).
2. NORMALIZE Persian (arabic kaf/yeh, diacritics, half-spaces).
3. GAZETTEER: company full/short names + نماد list from TSETMC
   Instrument search (verified endpoint family) for all 20 + parents.
4. MATCH: exact نماد-in-brackets first (precision), then company-name
   fuzzy (>=0.9), sector-category as prior only. Multi-symbol msgs ->
   split credit. No match -> sector tag, quarantined from symbol tests.
5. LINK: message_ts -> symbol -> sector -> event (CODAL publish_ts join
   within ±1 session) -> store (msg_id, symbol, sector, event_id, ts).
6. QA: precision sample 500 msgs/symbol; report coverage (% linked).

## Score (after text recovery): info 6, history 3, timestamps 5, research 6
News is the WEAKEST new leg: 1yr window, no text, sector-only. Do AFTER
book/tape/events exist.
