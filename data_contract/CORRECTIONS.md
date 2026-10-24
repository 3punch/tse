# Known errors in `BLUEPRINT.md`

The blueprint is shipped **as it was used**, not corrected, so that anyone auditing the
research can see what the pipeline actually believed at the time. These are the
discrepancies found during the work. Read this file before trusting §7 of the blueprint.

| # | Blueprint says | Reality | Impact |
|---|---|---|---|
| 1 | §7.1 — `bars_5m.ts_utc` is the **bar end** ("usable only at or after") | It is the **bar start** | 5 minutes of optimism. Harmless for daily features; must be fixed before any intraday work. |
| 2 | price band = 5% off the volume-weighted close | 3% off the **last print** | Manufactured 389 fake corporate actions; booked 35 real capital increases as −30% to −83% losses. |
| 3 | `hajm_mabna_ratio`, `saf_volume_ratio`, `legal_buy_ratio` treated as available | **Absent** — TSETMC returns 403 and the columns were never populated | The playbook's triple-barrier filters are structurally correct but not runnable without a new data feed. |
| 4 | `gold_fund_price`, `gold_fund_nav` in `macro_daily` | 100% null | M7 Stage 0 gate failed. |

## Evidence for #1 (bar start, not bar end)

Three independent checks, all in `docs/M6b_cleanup.md`:

1. The 09:00 stamp carries the day's **largest** volume (31.7 M vs 20.7 M at 09:05) — it is
   the first trading bar, not a pre-open placeholder.
2. The raw source contains exactly 42 bars, 09:00 → 12:25. Only start-stamping produces that.
3. The 12:30 stamp is a stub: 978 rows, median volume 61 k against 1.3 M at 12:25.

Consequence for `fill_order`: filtering `ts_utc > open` **skips the 09:00 bar**, the most
liquid bar of the day. That makes the M0 execution baselines conservative, not optimistic.
