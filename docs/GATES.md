# Gate log — BLUEPRINT.md §11

Every gate decision: date, evidence, who signed off. A gate is about
evidence, not about code being finished.

---

## M0 — foundations, simulator, baselines · 2026-10-19

**Verdict: PASS on engineering. CONDITIONAL on data sign-off** — four owner
items (A1–A4) must be confirmed before M1 results may be trusted. Recorded
by the coding agent; the owner has not signed yet.

### Evidence

**1. Test suite — 162 passed** (`pytest -q`, 17 s). Covers config + contracts
+ manifests, fee algebra and band rounding, wildcard band overrides, lock
detection, every fill-model property, the 2022 DST change and Jalali round
trips, ex-date adjustment, `adv20_value` truncation, macro unit breaks, the
11 backtester invariants (§8.9) and 10 known-answer metric tests (§8.10).

**2. Five baselines run end to end through the same simulator, same costs**
(`tsegold baselines`, 232 sessions, 2025-01-01..2025-12-31):

| Baseline | Terminal gold wealth | IR | Max rel. DD | Cost (rial) |
|---|---|---|---|---|
| `gold` | **0.9988** | 0.00 | 0.00% | 1.16 m |
| `equal_weight_stocks` | 0.2882 | −2.32 | 74.97% | 24.2 m |
| `fifty_fifty` | 0.6476 | −1.62 | 42.43% | 22.6 m |
| `trend_index_gold` | 0.6350 | −0.73 | 63.96% | 36.5 m |
| `momentum_top3` | 0.5116 | −1.23 | 65.16% | 30.1 m |
| `mean_reversion_bottom3` | 0.2881 | −1.89 | 76.26% | 120.5 m |

Gold ends at 0.9988 rather than 1.0 only because the first purchase pays the
fund fee (0.116%); the "no trades" invariant is proven exactly in
`test_gold_only_keeps_wealth_gold_exactly_one` (wealth_gold = 1.0 to 1e-12).

**3. Cost monotonicity** — `cost_mult` 1 → 2 never improves any baseline:

| Baseline | cost_mult 1 | cost_mult 2 |
|---|---|---|
| gold | 0.9988 | 0.9977 |
| equal_weight_stocks | 0.2882 | 0.2844 |
| fifty_fifty | 0.6476 | 0.6414 |
| trend_index_gold | 0.6350 | 0.5898 |
| momentum_top3 | 0.5116 | 0.5002 |
| mean_reversion_bottom3 | 0.2881 | 0.2703 |

**4. Fill pessimism** — `fill_mult` 0.5 changes nothing material
(equal-weight 0.2882 → 0.2880). At monthly turnover the 5% participation cap
is not the binding constraint; the binding constraints are locks and price.

**5. The ledger explains P&L** — `test_ledger_explains_pnl` reconciles
terminal rial wealth against quantity × price change minus fees minus
slippage to 1e-9, and `test_wealth_conservation_on_a_held_position` does the
same for a two-session hold.

**6. Data anomalies resolved during M0** (details in `docs/DATA_NOTES.md`
D1–D4, numbers in `reports/data_audit.md`):

- the band was reconstructed at 3% off the previous last print; the data
  says 5% off the previous VWAP closing price. Effect: 389 false ex-dates
  → 37; adjusted daily moves > 5% 48 → 11.
- reopening gaps were treated as halts and left unadjusted, booking ~35
  capital increases as −30%..−83% losses. Now adjusted.
- macro (gold/USD) was missing entirely; now wired from the owner's real
  series, 232/232 trading sessions, zero unit breaks.

Net effect on the bar: the equal-weight stock baseline fell from 0.51 to
0.29 terminal gold wealth once the spurious adjustments were removed.

### The bar to clear

No baseline beats gold. The best risky baseline (50/50) ends at 0.6476 with
IR −1.62 and a 42% relative drawdown. **Gold, at 0.9988 with zero drawdown,
is the bar** — any M2 system must beat 0.9988 in gold units after costs.
This is consistent with the Phase 1–13 postmortem: gold rose 2.69× in rial
during 2025 while the equal-weight portfolio fell ~22% in rial.

### Open items (blocking a full sign-off)

| # | Item | Owner action |
|---|---|---|
| A1 | Band is inferred (5%, VWAP reference), not published | confirm the 1404 band and any ±1% stress weeks → `configs/band_overrides.csv` |
| A2 | 37 corporate actions inferred from gaps, 35 at reopenings | confirm against a dividend / capital-increase calendar; 11 adjusted days still exceed 5% |
| A3 | Gold/USD absolute units unconfirmed (levels match neither gram nor coin quotes) | confirm unit and vehicle (§13.1); ratios are unaffected |
| A4 | `proceeds_reusable_same_day` flipped to true so rotation can execute | confirm with the broker (§6) |
| A5 | Telegram not ingested; sentiment provenance unknown | P1.1 + §13.8 |
| A6 | 20 symbols chosen by today's size (survivorship) | state the selection rule (§13.7) |
| A7 | One calendar year (232 sessions) | no statistical gate can be proven — see below |

---

## Statistical gates M1/M2 — BLUEPRINT.md section 13.5

Owner decision 2026-10: the data covers only 2025, about 200 sessions
(20 symbols). The statistical gates M1/M2 cannot be proven on this
sample and any pass must be reported as provisional:

- 200 sessions give roughly 10 non-overlapping 20-day evaluation
  blocks. A 90% bootstrap confidence interval over 10 blocks is too wide
  to demonstrate the acceptance thresholds
  (acceptance.bootstrap_ci_level, min_rolling_hit_rate_120d,
  max_rel_drawdown, min_dsr) with any power.
- `cv.min_train_days` is set to 120 in configs/default.yaml (was 250)
  so walk-forward splits can form at all on ~200 sessions; this is a
  sample-size accommodation, not evidence the gates are met.
- Until a multi-year sample is available, report every M1/M2 gate as
  UNPROVEN (small sample) regardless of the point estimate.
