# M14 — MiniMind MoE vs qwen extraction

Pre-registration sha256: `90315c2d9b13004e9b0711a26520879728fb60ee66d82cb1fd085aae020f560d`
Sample sha256: `4828fbfb39e2fc436fa1cd595aae0b5fb02ab6cb4502e6101b37932848afd604`

**Verdict: REJECT** (REVIEW only, not adoption)

| metric | value |
|---|---:|
| samples | 60 |
| ref_json_valid | 0.9500 |
| cand_json_valid | 0.8333 |
| ref_relevant_rate | 0.3667 |
| cand_relevant_rate | 0.2500 |
| event_agreement | 0.0333 |
| symbol_agreement | 0.0000 |
| direction_agreement | 0.0167 |
| exact_agreement | 0.4833 |
| ref_mean_latency_s | 8.6683 |
| cand_mean_latency_s | 1.5302 |

Agreement is not accuracy; qwen is a proxy reference.
No trading decision was changed.

## Comparison with M12 dense MiniMind

| metric | qwen M12 | dense M12 | qwen M14 | MoE M14 |
|---|---:|---:|---:|---:|
| valid JSON | 1.000 | 0.317 | 0.950 | 0.833 |
| relevant rate | 0.333 | 0.017 | 0.367 | 0.250 |
| event agreement | — | 0.000 | — | 0.033 |
| symbol agreement | — | 0.000 | — | 0.000 |
| direction agreement | — | 0.000 | — | 0.017 |
| mean latency | 8.60 s | 1.84 s | 8.67 s | 1.53 s |

The MoE model is a clear improvement over dense MiniMind: valid JSON rose from
31.7% to 83.3% and relevant-rate from 1.7% to 25%. It still fails the frozen
gate: JSON validity is below 0.95 and all three agreement gates are far below
their thresholds. The qwen reference in M14 had three 60 s timeouts, so its
valid JSON fell from 1.000 in M12 to 0.950; this is disclosed under the frozen
protocol rather than repaired after seeing results.

The lower exact agreement (0.483 vs 0.650 in M12) is not evidence of a better
model: the MoE candidate called more headlines relevant, so it disagreed with
qwen more often. Agreement is still not accuracy.
