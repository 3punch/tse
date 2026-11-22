# M12 pre-registration — MiniMind vs qwen news extraction (written before run)

**Written:** 2026-11-21, before any benchmark call.
**Status:** FROZEN. New infrastructure research line. It does NOT change the
trading engine, events table, or strategy verdict.

## 1. Question

Can `jingyaogong/minimind-3` (68 MB) replace `qwen3.5:4b` (3.3 GB) for the
project's Persian market-news extraction with acceptable loss in output
quality, so a future VPS deployment can be much smaller?

## 2. Data — fixed

`data/processed/tg_events.parquet`, columns `timestamp`, `channel_name`, `text`.

Sample rule, fixed now:

- keep rows with `text` length between 80 and 1500 characters;
- keep the 10 most frequent `channel_name` values;
- keep dates from 2025-01-01 onward;
- sort by `(timestamp, channel_name, text)`, deterministic RNG seed **42**;
- sample **60** rows without replacement.

No manual selection and no removal after seeing model outputs.

## 3. Procedure — fixed

For each sampled text, call the project's existing
`live.events.extract_ollama` prompt and post-processing, changing ONLY the
Ollama model name:

- reference: `qwen3.5:4b`
- candidate: `jingyaogong/minimind-3`

Identical temperature (0), `num_predict` (160), `think=False`, JSON format,
text truncation (1500 chars), and `trusted_symbol()` post-processing.
Each call gets a 60 s timeout; a failure counts as an empty extraction.

## 4. Metrics — fixed

| metric | definition |
|---|---|
| json_valid | share of calls whose model content parses as JSON |
| relevant_rate | share classified relevant |
| event_agreement | agreement on event_type when BOTH say relevant |
| symbol_agreement | agreement on symbol when qwen returns one |
| direction_agreement | agreement on direction when BOTH say relevant |
| exact_agreement | same relevant/event/type/symbol/direction |
| mean_latency_s | wall time per call |

Agreement is **not accuracy**: qwen is a proxy reference, not ground truth.
A PASS only authorizes a manual-review step; it never authorizes replacing
qwen in the live workbench.

## 5. Candidate gate (for further review only)

MiniMind is worth reviewing further only if ALL hold:

1. `json_valid >= 0.95`;
2. `symbol_agreement >= 0.85`;
3. `event_agreement >= 0.75`;
4. `direction_agreement >= 0.85`;
5. `mean_latency_s <= 1.5 × qwen latency`.

If any fails, do not tune MiniMind on the same 60 texts. A new sample and a
fresh pre-registration would be required.

## 6. Declared limitations

- 60 texts is small; noisy agreement differences are expected.
- No human gold labels; qwen itself can be wrong.
- MiniMind is a general 64M model, not finance-tuned.
- This benchmark says nothing about whether a smaller model changes the
  strategy's profitability. All such claims remain out of scope.
