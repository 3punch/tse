# Reopened research — M9 / M10 / M11

The owner asked on 2026-11-18 to reopen the search after the earlier stop rule.
Three NEW pre-registered lines were run. Each has its own frozen pre-registration
in `reports/`, its own trials in `reports/trial_registry.jsonl`, and a fixed
accept gate. No parameter sweep was allowed after a FAIL.

## Summary

| study | hypothesis | FULL CAGR vs gold | OOS-2025 CAGR | gate | verdict |
|---|---|---:|---:|---|---|
| M9 | 60-day gold trend → gold or cash | −0.1292 | −0.2366 | >+2% both, DD>−20%, <12 switches/yr | **FAIL** |
| M10 | Emami coin premium z<−1 → coin, else gold | **+0.0241** | +0.0090 | same | **FAIL** (OOS below +2%) |
| M11 | 18k/24k spread z<−1 → 18k, else 24k | +0.0026 | 0.0000 | same | **FAIL** |

M10 is the closest result this project has ever produced: FULL passes every
criterion, with only 7 switches and −4.5% max drawdown, and OOS is **positive**
(+0.9%/yr) but below the pre-registered +2% bar. Because the gate was fixed
before the run, this is a FAIL, not a discovery. Bahar (diagnostic) was negative.

M11 is essentially flat and closed. M9 lost substantially — trend timing could
not beat a secular gold bull market.

## Why M10 matters even though it failed

It is the first line where the gross edge (~3.1% per 10-day signal, measured in
M7c) clearly survives the 1.25% cost. The remaining problem is **statistical,
not economic**: only 7 switches in FULL and 5 in OOS. That is far too few
independent bets to distinguish skill from luck, which is exactly why the
pre-registered OOS threshold cannot be waived after seeing the number.

## M12 — MiniMind 3 vs qwen news extraction (infrastructure only)

Pre-registration: `reports/M12_EXTRACTION_PREREG.md`. Sixty deterministic
Telegram headlines were extracted by both models using the identical prompt
and post-processing. Result: **REJECT** for replacing qwen.

| metric | qwen | MiniMind |
|---|---:|---:|
| valid JSON | 1.000 | 0.317 |
| relevant rate | 0.333 | 0.017 |
| event agreement | — | 0.000 |
| symbol agreement | — | 0.000 |
| direction agreement | — | 0.000 |
| mean latency | 8.60 s | 1.84 s |

MiniMind is much faster but fails the basic output contract: it rarely returns
parseable JSON and almost never recognises a market-relevant headline. The
0.65 "exact agreement" is misleading — both models mostly returned "irrelevant".
No trading decision changed. The model remains pulled in Ollama for
inspection, but the live extractor still uses `qwen3.5:4b`.

## M14 — MiniMind-3-MoE extraction (infrastructure only)

Pre-registration: `reports/M14_EXTRACTION_PREREG.md`. New deterministic sample
(seed 43, not the M12 seed 42) of 60 Telegram headlines. The MoE candidate is
198M total / 64M active parameters and appears as 211 MB in Ollama.

Result: **REJECT**, but materially better than dense MiniMind in M12.

| metric | qwen M12 | dense M12 | qwen M14 | MoE M14 |
|---|---:|---:|---:|---:|
| valid JSON | 1.000 | 0.317 | 0.950 | 0.833 |
| relevant rate | 0.333 | 0.017 | 0.367 | 0.250 |
| event agreement | — | 0.000 | — | 0.033 |
| symbol agreement | — | 0.000 | — | 0.000 |
| direction agreement | — | 0.000 | — | 0.017 |
| mean latency | 8.60 s | 1.84 s | 8.67 s | 1.53 s |

MoE improved JSON validity and relevant-rate substantially, but still failed
the frozen gate: JSON < 0.95 and all agreement metrics far below thresholds.
The qwen reference in M14 had three 60 s timeouts (valid JSON 0.950); this was
not repaired after seeing results. Exact agreement fell to 0.483 because the
candidate called more headlines relevant — not because it was better.
No trading decision changed; live extraction remains qwen3.5:4b.

## Trial discipline

- Main registry: 230 rows after M9/M10/M11/M12/M13/M14 (up from 200).
- M10 rows were first written to a separate file because Windows locked the
  main registry, then merged verbatim; no row changed.
- Every arm is `research / UNVALIDATED`. No live order, no broker credentials.

## What a real next step would require

A NEW pre-registered study with a different source of independent bets — not a
threshold tweak on M10. Candidates that have NOT been tested here:
point-in-time fundamental/quality data for a broader equity universe, or a
genuinely different asset pair with enough switches to reach statistical power.
Any such study must use the same gate and registry.

Do not read this as a trade recommendation. The paper-only verdict remains in
force until a pre-registered study passes.
