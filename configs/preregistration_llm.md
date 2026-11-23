# LLM decision agent pre-registration

Written 2026-11-23, before the first evaluation run.
Status: **FROZEN for G1 (process/audit correctness)**.

## Question

Can an LLM agent produce an auditable `BUY/SELL/HOLD` proposal without
weakening the paper engine's hard safety rules? This is a process study, not a
profitability claim.

## Model and prompt

- Model: `qwen3.5:4b` via the existing Ollama service.
- Prompt version: `llm-decision-v1`.
- Decision rule: `llm-agent-v1`.
- Scorer remains an INPUT: `h3` when genuinely loadable, else `momentum`.
- LLM sees only bounded JSON: top-5 ranked candidates, cadence state, flat or
  open position, sleeve, cost, HORIZON, up to 8 structured news events.
- No raw headline text, no prices, no quantities, no broker credentials.

## Safety envelope (fixed)

Hard rules, in order: valid proposal, open-position check for SELL, cadence,
flat-only entry, HORIZON exit, symbol allowlist, rank gate, cost/sleeve
consistency, halted-symbol check, paper-only veto.
Any violation converts the proposal to HOLD / REJECT / OBSERVE and sets
`llm_veto=1`. With `trading_enabled=false`, no BUY/SELL can reach the broker.

## Gate G1 — required before any performance discussion

1. 100% of evaluated decisions in LLM mode have parseable `llm_event`.
2. `llm_veto` matches the envelope in every reviewed row.
3. Zero orders while `trading_enabled=false`.
4. Zero unvetoed hallucinated symbols.
5. LLM unavailable or malformed → `heuristic_fallback`, cycle completes.
6. Cadence HOLD anchor, HORIZON exit, sleeve and cost unchanged.

Gate G2 (net-of-cost performance vs gold) is a SEPARATE future study with its
own pre-registration and trial budget. This document does not authorize it.

## Trial registry

Every evaluated configuration must be appended to
`reports/trial_registry.jsonl` with `source="llm-agent"`.
