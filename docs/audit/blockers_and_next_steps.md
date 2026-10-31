# Audit — Blockers & Prioritized Next Steps

**Audit date:** 2026-02-10 · **Basis:** evidence in `docs/audit/*` (this folder).

## Executive recommendation

> **Priority 1: fix data quality (Phase 16 validator + pilot holes).**
> **Priority 2: reconstruct/verify Phase 14 results** (accounting audit) — but expect it to *confirm* "no alpha," not overturn it.
> **Priority 3: run true walk-forward (Phases 10/11/13) to manufacture the missing execution evidence.**
> **Do NOT stop research entirely yet** — the pipeline is coherent and Phase 15 already identified the real information bottleneck (L2 book + queue + tick tape). But **do not fund or deploy any strategy** on current evidence; there is no tradable edge.

---

## Blockers (ordered)

| # | Blocker | Severity | Blocks | Fix |
|---|---|---|---|---|
| B1 | `phase16_validate.py` SyntaxError @ L830 — validator cannot run | **Critical** | Phase 17 masking; any L2-based edge | Repair L829-867 (see `phase16_findings.md` §5); add regression test; remove ad-hoc patch scripts |
| B2 | Phase 16 pilot data holes (3 L2 + 4 tape cells; SYNC holes) | High | trustworthy L2 features | Mask problem afternoons (Phase 17), or acquire from a paginated source |
| B3 | No `coverage_masks.json` artifact | Medium | downstream feature masking | Regenerated automatically once B1 fixed |
| B4 | Phase-14 backtest accounting self-flagged "VERIFY" (forward-return slicing) | High | trust in +519%/+343% | Trade-level audit; rewrite equity path to daily mark-to-market |
| B5 | Survivorship: fixed 20 tickers, delisted excluded | Med-High | any headline alpha | Re-run on a delisted-inclusive universe |
| B6 | No trial grid → no DSR/PBO; multiple-testing uncontrolled | Med-High | significance claims | Log every config; compute deflated Sharpe / PBO |
| B7 | Phases 10/11/13 have zero run artifacts | Medium | reproducibility of "the battery" | Execute and archive logs/CSVs |
| B8 | News↔symbol mapping 14.6%; news is 2025-only | Medium | sentiment feature value | Improve entity resolution; or drop news from multi-year models |
| B9 | Gold/USD are price proxies, not NAV; no Ayar ETF | Low (unless NAV-arb pursued) | NAV-arbitrage framing | Source real NAV or abandon that thesis |

## Concrete next steps

**Now (P0 — unblock the gate):**
1. Repair `phase16_validate.py:829-867`; keep thresholds at L31-40 unchanged.
2. Add `tests/test_phase16_verdict.py`: a known-bad fixture must yield `PILOT_DATA_NEEDS_FIX`. This guards against future silent suppression.
3. Re-run validator; confirm identical 3 failures + regenerated `coverage_masks.json`.
4. `git init` a real history, commit, and delete `fix_line640.py` / `fix_section8.py` / `insert_masks.py`.

**Next (P1 — establish whether any edge is real):**
5. Rewrite the Phase-14 equity engine to compound daily returns of the held basket (no forward-return slicing). Re-run Track A/D.
6. Re-run Phase 14 on a **delisted-inclusive** universe; compute deflated Sharpe and PBO with a full trial log.
7. Execute Phase 10 walk-forward and Phase 13 PPO end-to-end; archive artifacts (closes B7).

**Then (P2 — the actual information bottleneck, per Phase 15):**
8. Acquire L2 depth + queue + tick tape (the only untested friction-adjacent edge) and a corporate-action calendar.
9. Only after B1-B6 are closed and Phase 16 reports `PILOT_DATA_READY` (with masks) should any new model be trained.

## What NOT to do (evidence-based)

- **Do not train another OHLCV model.** 13 phases + 9 tracks already show SNR≈0 on daily OHLCV (Phase 14 verdict; `next_research_plan.md`).
- **Do not treat +519%/+343% as alpha.** 93–97% MaxDD, single-year, break-even 200bps, reachable by random-top-k + beta.
- **Do not claim production-readiness.** No tests, no CI, git empty, validator broken.

## Stop / continue criteria

- **Continue research** iff: (a) Phase 16 reaches `PILOT_DATA_READY` after masking, AND (b) a delisted-inclusive, accounting-corrected Phase 14 still shows a positive deflated Sharpe with MaxDD < 40% and break-even < 100bps.
- **Stop the daily-OHLCV strategy line** now (it has failed the above repeatedly) and redirect effort to L2/tick/corporate-action data as Phase 15 recommends.
