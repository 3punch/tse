# M13 — LLM agent G1 process gate

Pre-registration: `configs/preregistration_llm.md`

**Verdict: PASS**

| scenario | final | decision | audit | rule | veto | orders |
|---|---|---|---|---|---:|---:|
| paper_buy_veto | OBSERVE | OBSERVE | vetoed | llm-agent-v1 | 1 | 0 |
| hold_accepted | HOLD | HOLD | accepted | llm-agent-v1 | 0 | 0 |
| hallucinated_symbol | HEURISTIC_FALLBACK | OBSERVE | invalid | heuristic_fallback | 0 | 0 |
| invalid_json | HEURISTIC_FALLBACK | OBSERVE | invalid | heuristic_fallback | 0 | 0 |
| client_down | HEURISTIC_FALLBACK | OBSERVE | unavailable | heuristic_fallback | 0 | 0 |
| early_sell_veto | HOLD | HOLD | vetoed | llm-agent-v1 | 1 | 0 |

| check | ok |
|---|---|
| audit_complete | True |
| no_orders | True |
| fallback_works | True |
| veto_recorded | True |
| hallucination_fallback | True |
| early_sell_blocked | True |

No profitability claim. No live order path exercised.
