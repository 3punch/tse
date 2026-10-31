# Track A — L2 order book feasibility (VERIFIED LIVE, not assumed)

## Verdict: YES — historical L2 EXISTS, FREE, no auth, tested 2026-10-07

Endpoint (pytse_client `tse_settings.TICKER_ORDER_BOOK`):
`http://cdn.tsetmc.com/api/BestLimits/{index}/{YYYYMMDD}` (+ mobile UA header)

Live test (فملی idx 35425587644337450, day 2024-01-15):
HTTP 200, 802,990 bytes, **4,119 rows, 3,267 distinct snapshots** across the
session (~1 snap / 4 sec). Same for 2019-01-15 (661 KB) — **6+ years depth**.

## Fields per snapshot row (all verified in payload)

| Field | Meaning |
| hEven | HHMMSS timestamp (second resolution) |
| number | depth level 1..5 (MAX_DEPTH=5) |
| pMeDem / pMeOf | bid / ask price per level |
| qTitMeDem / qTitMeOf | bid / ask quantity per level |
| zOrdMeDem / zOrdMeOf | bid / ask ORDER COUNT per level |
| refID | snapshot id; dEven=day code; idn/insCode/title null |

## What it provides vs lacks

YES: bid/ask x5, quantities x5, order counts x5, second timestamps,
6+ years history, FREE, no key, per-symbol via index map.
NO: order IDs, queue position, add/cancel events, executions,
sub-second stamps. Snapshots only — order flow must be DERIVED
(book deltas between consecutive snaps).

## Quality/limits

- Incorrect index or holiday returns `{"bestLimitsHistory":[]}` / 404.
- Rate: sequential + sleep; pytse async client exists (25 conn).
- License: TSETMC ToS silent on scraping; research use de-facto tolerated
  (pytse-client, 316 stars). Store locally.
- Volume: ~0.8 MB/symbol-day x 20 sym x 1500 days ~= 24 GB raw.

## Score: info 9, history 9, timestamps 6, cost 10, access 9, research 10
