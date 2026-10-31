# Tracks E/F — USD-gold intraday + fundamentals (honest status)

## E: USD/gold intraday — NOT AVAILABLE at research grade

Tested 2026-10-07: Nobitex API TLS-handshake timeout; TGJU no history
endpoint; Bonbast docs 403; brsapi free key REVOKED (401 on documented
demo key). Have: daily USD (2103d) + gold عیار (1954 bars) — sufficient
for daily sync (TSE calendar join) but NO intraday sync possible.
Intraday FX would need a residential-IR collector or paid vendor.
Score: info 5, history 2, timestamps 2, access 3. LOW PRIORITY.

## F: Fundamentals — AVAILABLE but second-hand unless paid

- pytse_client: shareholders history, client types, financial INDEX
  history (free, TSETMC-sourced). Statements per-symbol: NOT in client.
- CODAL HTML/XBRL per letter: free but per-letter parse job.
- Bulk point-in-time numbers: codal724.ir paid API (wallet, per-row IRR,
  rate-limited) or RayanBourse SEDRA (commercial REST/JSON).
- RULE: statement rows keyed by publish_ts (NOT period end); XBRL viewer
  1.4.0.0 taxonomy for field map. Never backfill revised values.
- Score: info 6, history 7, timestamps 7 (publish_ts), cost 5, access 6.
  NICE-TO-HAVE (monthly reports join well with events leg).
