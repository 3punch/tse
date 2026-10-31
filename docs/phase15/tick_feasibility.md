# Track B — Tick/trade tape feasibility (VERIFIED LIVE)

## Verdict: YES — per-trade tape EXISTS, FREE, tested 2026-10-07

Endpoint (pytse_client `TICKER_TRADE_DETAILS`):
`http://cdn.tsetmc.com/api/Trade/GetTradeHistory/{index}/{YYYYMMDD}/true`

Live test (فملی, 2024-01-15): HTTP 200, 273 KB.
Fields: `hEven` (HHMMSS), `nTran` (seq), `pTran` (price),
`qTitTran` (qty), `canceled` flag. NO aggressor/buyer-seller flag,
NO trade ID beyond sequence.

## Aggressor reconstruction

Lee-Ready tick rule on (price vs prevailing mid from L2 snap <= tape time):
TSE is a pure limit-order book, no market-maker prints, so quote rule
dominates; tick test breaks ties. Expected accuracy 70-85% (no ground
truth — validate via imbalance->fwd return calibration, not labels).

## Score: info 8, history 9, timestamps 6, cost 10, access 9, research 9
