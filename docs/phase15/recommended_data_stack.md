# Recommended minimum-viable data stack (Phase 16 gate)

## MUST HAVE (free, verified, highest new-information EV)

1. TSETMC historical L2 (BestLimits x5, ~24 GB) — queue/lock prediction,
   imbalance, depth slope, book-derived flow. NOTHING in Ph1-14 overlaps it.
2. TSETMC trade tape (per-trade px/qty/seq, ~8 GB) — Lee-Ready aggressor,
   trade-size distribution, tape-book join.
3. CODAL calendar (publish_ts-keyed, paginated crawl) — real event study.
4. Existing daily OHLCV + USD/gold daily (owned) — sync backbone.

## NICE TO HAVE

5. Monthly-report XBRL numbers (publish_ts-keyed PIT table).
6. Telegram text recovery + gazetteer linker (sector->symbol upgrade).
7. codal724 paid API only if per-letter parse proves too slow.

## LOW PRIORITY / WASTE

- Intraday FX (unobtainable), order IDs/queue-pos (do not exist publicly),
  another OHLCV indicator model (SNR~0 proven), FinBERT re-score before
  entity resolution (premature — mapping first).

## Storage sketch

raw_l2/ (date/symbol, ~24GB) + raw_tape/ (~8GB) + dim_events/ (CODAL,
PIT-keyed) + feat_1min/ (bars+imbalance+flow) — all parquet, hash-pinned
crawl logs for reproducibility.
