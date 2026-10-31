# PHASE 15 VERDICT — is there NEW INFORMATION worth Phase 16?

1. Historical TSE L2? YES — BestLimits x5, 2019->today, FREE, verified
   200 + 4,119 rows/3,267 snaps in one sample day. (Snapshots, not orders.)
2. Historical tick data? YES — per-trade px/qty/seq, FREE, verified 200.
3. Order-flow info? DERIVABLE (book deltas + Lee-Ready on quote rule),
   70-85% est. True order IDs / queue position: DO NOT EXIST publicly.
4. Corporate-event timestamps? YES — CODAL public API, minute stamps,
   159,903 letters, symbol-linked. Numbers-bulk needs paid API or parsing.
5. Telegram->symbol mapping? POSSIBLE but WEAK: 2025-only, sector labels,
   no text column — needs text recovery + gazetteer first. Do AFTER book.
6. Minimum new dataset for Phase 16: L2 snapshots + trade tape +
   CODAL calendar + owned daily OHLCV/FX. All free, all verified today.
7. Waste of time: intraday FX chase, order-ID hunt, any new OHLCV-indicator
   / Transformer / PPO on daily bars, sentiment re-score before linkage.

## Gate decision

Phase 16 (crawl book+tape+events, then queue/lock + imbalance research)
IS JUSTIFIED — the information is new, free, and untested in Ph1-14.
No modeling until the crawl lands. No live capital until a book-derived
edge passes the Phase-14 gate (class A rules unchanged).
