# Track C — Corporate events / CODAL (VERIFIED LIVE)

## Verdict: YES — public JSON search API, no key, 159,903 letters

Endpoint (tested 2026-10-07, HTTP 200):
`https://search.codal.ir/api/search/v2/q?...&PageNumber=N&search=true`
Per letter: Symbol, CompanyName, Title, LetterCode, TracingNo,
**SentDateTime + PublishDateTime** (Persian `YYYY/MM/DD HH:MM:SS`),
HasHtml, report URL `/Reports/Decision.aspx?LetterSerial=...`.

## Precision for event studies

Minute resolution, dual stamps (sent vs published — use PUBLISHED).
Jalali->Gregorian conversion required (jdatetime).
Filterable: audited/unaudited, consolidatable, letter type, company state.

## Gaps

No bulk historical dump (paginate ~8000 pages); no push/webhook on public
tier; financial-statement NUMBERS need HTML/XBRL parse per letter
(official bulk numbers live behind RayanBourse/codal724.ir paid API:
X-API-Key, wallet per-row IRR, 60/min + 2000/hr limits).

## Canonical schema

letter_id | symbol | company | title | letter_code | tracing_no |
sent_ts | publish_ts (event time) | audited | consolidated | url | ingested_at

## Score: calendar 9, timestamps 8, numbers-bulk 4, cost 9, access 8
