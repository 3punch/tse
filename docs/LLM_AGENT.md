# LLM decision agent — current state

The live engine now has a research decision mode in which a local LLM proposes
`BUY / SELL / HOLD`, and a hard safety envelope decides what may actually be
recorded. This is **paper-only and UNVALIDATED**.

## What changed

- `live/llm_agent.py`: bounded JSON context, strict parser, injectable Ollama
  client, 15 s timeout, audit event, fallback signal.
- `live/safety.py`: ordered veto checks — valid proposal, SELL needs a position,
  cadence, flat-only entry, HORIZON exit, symbol allowlist, rank gate,
  cost/sleeve consistency, halted symbol, paper-only.
- `live/engine.py`: new step between exits and entries. The existing
  `_record()` and `broker` paths are unchanged. Every LLM-mode decision writes
  `llm_event` and `llm_veto`.
- `live/strategies.py` / `live/runtime.py`: `decision_mode=llm` is the default.
- `live/api.py` / `live/static/app.js`: overview reports `decision_mode`,
  `llm_model`, `llm_available`, `llm_rule_hash`, `llm_prompt_version`; UI shows
  a decision-mode badge and exposes LLM audit fields in decision queries.
- `requirements-web.txt`, `Dockerfile`, `docker-compose.yml`: catboost,
  `phase1_features.py` and `final_5min` are present so h3 can be a real INPUT
  signal in the web container.
- `configs/preregistration_llm.md`: frozen G1 process gate. No profit claim.

## What the LLM sees

Top-5 ranked candidates, their score and h3 probability, cadence state, flat or
open position, threshold, sleeve, round-trip cost, HORIZON and up to 8
**structured** news events. No raw headline text, no prices, no quantities and
no broker credentials.

## What the LLM cannot do

- place an order (`trading_enabled=false`);
- invent a ticker (symbol allowlist + strict parser);
- exit before the 3-session HORIZON;
- bypass cadence, rank gate or halted-symbol rules;
- silently replace the scorer label (`rule_hash` still names the scorer;
  `decision_rule` inside `llm_event` names the LLM rule).

## G1 process gate

`reports/llm_agent_g1_report.md`: **PASS** on six fake-LLM scenarios.

| check | result |
|---|---|
| audit complete | true |
| zero orders in paper mode | true |
| fallback works on invalid JSON / client down | true |
| veto flag matches envelope | true |
| hallucinated symbol blocked | true |
| early SELL blocked | true |

Trial registry: six rows with `source="llm-agent"`.

## Live container verification

After rebuilding with catboost and the `final_5min` mount:

- `GET /api/health` → `{"ok": true, "service": "web", "trading_enabled": false}`.
- `GET /api/overview` meta → `decision_mode=llm`,
  `llm_model=qwen3.5:4b`, `llm_prompt_version=llm-decision-v1`,
  `llm_rule_hash=llm-agent-v1`, `scorer_actual=h3`, `trading_enabled=false`.
- Docker uses `/api/health` for the health probe; `/api/overview` is too slow
  on a cold start (~10 s) because it loads the h3 scorer.
- `llm_available` is `null` until the first real Ollama probe, which is honest
  rather than claiming availability without evidence.

## Important limitation

G1 proves process and audit correctness. It does **not** show profitability.
Gate G2 (net-of-cost performance vs gold) needs a separate pre-registration and
trial budget. The project verdict remains: no validated system beats gold.
