# Phase 15 source catalogue (what was checked, with proof level)

- TSETMC cdn BestLimits/TradeHistory: VERIFIED HTTP 200 + payloads above.
- pytse_client 0.19.1 source-read (tse_settings/orderbook/trade_details):
  endpoint patterns + field maps confirmed in installed code.
- CODAL search API: VERIFIED 200, Total=159903 sample payload.
- codal724.ir API docs: DOCUMENTED (key+wallet+limits quoted).
- brsapi.ir: DOCUMENTED products, but demo key 401 REVOKED — no free data.
- TGJU/Bonbast/Nobitex: re-FAILED from here (no endpoint/403/timeout).
- Telegram parquet: MEASURED (119k, sector-only, 2025-only, no text col).
- USD/gold CSVs: OWNED daily (verified shapes in Ph12).
