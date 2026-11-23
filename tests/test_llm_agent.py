"""Hermetic tests for the LLM decision agent and its safety envelope."""

from __future__ import annotations

from live import llm_agent, safety

CTX = {
    "schema_version": 1,
    "trading_enabled": False,
    "horizon_sessions": 3,
    "cadence": {"may_decide": True, "reason": "cadence reached"},
    "flat": True,
    "open_position": None,
    "candidates": [
        {"rank": 1, "symbol": "فولاد", "score": 0.95,
         "proba": 0.41, "detail": "p=0.41 rank=0.95"},
        {"rank": 2, "symbol": "وبملت", "score": 0.80,
         "proba": 0.33, "detail": "p=0.33 rank=0.80"},
    ],
    "candidate_count": 20,
    "threshold": 0.90,
    "sleeve": 0.25,
    "cost_rt": 0.0125,
    "news_events_untrusted": [],
}
CFG = {"trading_enabled": False, "horizon_sessions": 3,
       "sleeve": 0.25, "cost_rt": 0.0125}


def _client(text: str):
    return lambda _: text


def test_parse_valid_and_rejects_bad_values():
    ok = llm_agent.parse_proposal(
        '{"action":"BUY","symbol":"فولاد","reason":"قوی است","confidence":0.7}',
        ["فولاد", "وبملت"])
    assert ok["action"] == "BUY" and ok["symbol"] == "فولاد"
    bad = [
        '{"action":"BUY","symbol":"FOLAD","reason":"x","confidence":0.7}',
        '{"action":"BUY","symbol":"فولاد","reason":"x","confidence":1.2}',
        '{"action":"SELL","symbol":null,"reason":"x","confidence":0.5}',
        'not json',
    ]
    for text in bad:
        assert llm_agent.parse_proposal(text, ["فولاد"]) is None


def test_propose_uses_injected_client_and_audits_prompt():
    result = llm_agent.propose(
        CTX, client=_client('{"action":"HOLD","symbol":null,"reason":"صبر","confidence":0.6}'))
    assert result.proposal["action"] == "HOLD"
    assert result.audit["prompt_hash"].startswith("sha256:")
    assert result.audit["status"] == "responded"


def test_propose_falls_back_on_timeout():
    def boom(_):
        raise TimeoutError("timeout")
    result = llm_agent.propose(CTX, client=boom)
    assert result.proposal is None
    assert result.audit["status"] == "unavailable"
    assert "TimeoutError" in result.audit["error"]


def test_safety_paper_only_preserves_proposal():
    proposal = {"action": "BUY", "symbol": "فولاد", "reason": "x", "confidence": 0.8}
    out = safety.enforce(proposal, CTX, CFG)
    assert out["final_action"] == "OBSERVE" and out["vetoed"] is True
    assert out["audit"]["proposal"]["action"] == "BUY"
    assert any(c["name"] == "paper_only" for c in out["checks"])


def test_safety_rejects_low_rank_and_hallucinated_symbol():
    proposal = {"action": "BUY", "symbol": "فولاد", "reason": "x", "confidence": 0.8}
    ctx = dict(CTX, threshold=0.99)
    assert safety.enforce(proposal, ctx, CFG)["final_action"] == "REJECT"
    hallucinated = dict(proposal, symbol=" fictitious ")
    assert safety.enforce(hallucinated, CTX, CFG)["final_action"] == "REJECT"


def test_safety_hold_and_cadence():
    hold = {"action": "HOLD", "symbol": None, "reason": "x", "confidence": 0.5}
    assert safety.enforce(hold, CTX, CFG)["final_action"] == "HOLD"
    ctx = dict(CTX, cadence={"may_decide": False, "reason": "3/20"})
    buy = {"action": "BUY", "symbol": "فولاد", "reason": "x", "confidence": 0.8}
    assert safety.enforce(buy, ctx, CFG)["final_action"] == "HOLD"


def test_safety_blocks_early_sell_and_halted():
    ctx = dict(CTX, flat=False,
               open_position={"symbol": "فولاد", "held_sessions": 1})
    sell = {"action": "SELL", "symbol": "فولاد", "reason": "x", "confidence": 0.8}
    assert safety.enforce(sell, ctx, CFG)["final_action"] == "HOLD"
    halted = safety.enforce(
        sell, ctx, CFG, halted_fn=lambda _: (True, "NO_FILL_HALTED"))
    assert halted["vetoed"] is True


def test_safety_accepts_buy_when_trading_enabled():
    cfg = dict(CFG, trading_enabled=True)
    buy = {"action": "BUY", "symbol": "فولاد", "reason": "x", "confidence": 0.8}
    out = safety.enforce(buy, CTX, cfg, halted_fn=lambda _: (False, ""))
    assert out["final_action"] == "BUY" and out["vetoed"] is False


def test_prompt_hash_is_stable():
    assert llm_agent.prompt_hash() == llm_agent.prompt_hash()
