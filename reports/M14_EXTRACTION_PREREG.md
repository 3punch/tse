# M14 pre-registration — MiniMind-3-MoE vs qwen extraction (written before run)

**Written:** 2026-11-23, before any M14 benchmark call.
**Status:** FROZEN. Infrastructure research only. No trading decision changes.

## 1. Question

Can `jingyaogong/minimind-3-moe` replace `qwen3.5:4b` for Persian market-news
extraction with acceptable loss in output quality? This follows M12, where the
dense 64M MiniMind model was rejected. The MoE model is 198M total / 64M active
parameters and is listed as ~211 MB in Ollama.

## 2. Why a new pre-registration

M12 fixed sample seed **42** and its gate failed. Tuning the MoE variant on the
same 60 texts would be data snooping. This study therefore uses a **fresh
sample seed 43**, with the same frozen acceptance gate as M12.

## 3. Data — fixed

`data/processed/tg_events.parquet`, columns `timestamp`, `channel_name`, `text`.

Sample rule, fixed now:

- keep rows with `text` length between 80 and 1500 characters;
- keep the 10 most frequent `channel_name` values;
- keep dates from 2025-01-01 onward;
- sort by `(timestamp, channel_name, text)`, deterministic RNG seed **43**;
- sample **60** rows without replacement.

No manual selection and no removal after seeing model outputs.

## 4. Procedure — fixed

For each sampled text, call the project's existing
`live.events.extract_ollama` prompt and post-processing, changing ONLY the
Ollama model name:

- reference: `qwen3.5:4b`
- candidate: `jingyaogong/minimind-3-moe`

Identical temperature (0), `num_predict` (160), `think=False`, JSON format,
text truncation (1500 chars), and `trusted_symbol()` post-processing.
Each call gets a 60 s timeout; a failure counts as an empty extraction.

## 5. Metrics — fixed

Same as M12:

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

## 6. Candidate gate — fixed

MiniMind MoE is worth further review only if ALL hold:

1. `json_valid >= 0.95`;
2. `symbol_agreement >= 0.85`;
3. `event_agreement >= 0.75`;
4. `direction_agreement >= 0.85`;
5. `mean_latency_s <= 1.5 × qwen latency`.

If any fails, do not tune on the same 60 texts.

## 7. Declared limitations

- 60 texts is small; noisy agreement differences are expected.
- No human gold labels; qwen itself can be wrong.
- MiniMind MoE is not finance-tuned.
- Ollama exposes a compressed 211 MB artifact; the project page's ~1.0 GB is
  an execution-memory estimate, not necessarily the downloaded file size.
- This benchmark says nothing about strategy profitability.
