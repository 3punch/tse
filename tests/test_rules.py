"""Tests for the declarative strategy-rule DSL and its benchmark hook."""

from __future__ import annotations

import json

import pytest

from live import benchmark, rules


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def test_example_is_valid_and_hash_is_canonical():
    spec = rules.example()
    norm, errors = rules.validate(spec)
    assert errors == []
    assert norm["weights"]["mode"] == "top1"
    h = rules.rule_hash(spec)
    assert h.startswith("user-dsl-") and len(h) == len("user-dsl-") + 16
    shuffled = {k: spec[k] for k in reversed(list(spec))}
    assert rules.rule_hash(shuffled) == h
    original = json.loads(json.dumps(spec))
    rules.validate(spec)
    assert spec == original                      # never mutates the caller


def test_unknown_and_forged_fields_are_rejected():
    spec = rules.example()
    _, e1 = rules.validate({**spec, " profit_guess ": 0.99})
    assert any("unknown top-level keys" in x for x in e1)
    for field in ("status", "verdict", "evidence", "source"):
        _, errs = rules.validate({**spec, field: "BEST"})
        assert any(field in x for x in errs)
    _, e2 = rules.validate({**spec, "entry": {"metric": "rank", "op": "gt",
                                              "value": 1, "surprise": True}})
    assert any("unknown keys" in x for x in e2)


def test_metrics_operators_and_modes_are_allowlisted():
    spec = rules.example()
    for bad in ({"metric": "os_system", "op": "gt", "value": 1},
                {"metric": "rank", "op": "eval", "value": "1+1"},
                {"metric": "rank", "op": "gt", "value": "unknown_threshold"}):
        _, errs = rules.validate({**spec, "entry": bad})
        assert errs
    _, errs = rules.validate({**spec, "weights": {"mode": "equal"}})
    assert errs and "not supported" in errs[0]
    _, errs = rules.validate({**spec, "weights": {"sleeve": 1.7}})
    assert errs


def test_between_bounds_and_threshold_references():
    spec = rules.example()
    good = {**spec, "entry": {"metric": "rank", "op": "between",
                              "value": [0.4, 0.9]}}
    _, errs = rules.validate(good)
    assert errs == []
    fn = rules.compile_rule(good)
    full = {"gold_trend": 0.01, "excess_5d": 0.02, "cost_rt": 0.01}
    assert fn({**full, "rank": 0.5})["action"] == "BUY"
    assert fn({**full, "rank": 0.2})["action"] == "HOLD"
    bad = {**spec, "entry": {"metric": "rank", "op": "between",
                             "value": [0.9, 0.4]}}
    assert rules.validate(bad)[1]


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def test_compiled_rule_handles_missing_metrics_and_exit():
    fn = rules.compile_rule(rules.example())
    assert fn({"rank": 0.99, "excess_5d": 0.02, "cost_rt": 0.01,
               "gold_trend": 0.01})["action"] == "BUY"
    assert "missing:" in fn({})["reason"]
    assert fn({"held_sessions": 3})["action"] == "SELL"
    assert fn.spec["id"] == "top1_mom_gate"
    assert fn.rule_hash == rules.rule_hash(rules.example())


def test_audit_descriptor_is_always_unvalidated():
    d = rules.audit_descriptor(rules.example())
    assert d["status"] == "research"
    assert d["verdict"] == "UNVALIDATED"
    assert d["source"] == "user-dsl"
    assert d["rule_hash"].startswith("user-dsl-")


def test_compile_rejects_invalid_specs():
    with pytest.raises(ValueError):
        rules.compile_rule({"version": 99, "id": "x"})


# ---------------------------------------------------------------------------
# Benchmark integration (additive only)
# ---------------------------------------------------------------------------
@pytest.mark.realdata
def test_custom_rule_adds_one_unvalidated_arm_without_changing_default_arms():
    p, g, q = benchmark._data()
    kw = {"window": "1y", "cost_rt": 0.0125,
          "rebalance_sessions": 10, "sleeve": 0.25}
    base = benchmark.compute(p, g, q, **kw)
    custom = benchmark.compute(p, g, q, **kw,
                               custom_rule=rules.compile_rule(rules.example()))
    assert len(base["arms"]) == 4
    assert len(custom["arms"]) == 5
    assert base["arms"] == custom["arms"][:4]      # byte-identical existing arms
    arm = custom["arms"][-1]
    assert arm["id"] == "user_rule"
    assert arm["status"] == "research"
    assert arm["verdict"] == "UNVALIDATED"
    assert arm["rule_hash"] == rules.rule_hash(rules.example())
    assert any("UNVALIDATED" in x for x in custom["disclosure"])
    json.dumps(custom, ensure_ascii=False, allow_nan=False)


@pytest.mark.realdata
def test_unknown_rule_key_raises_value_error():
    with pytest.raises(ValueError, match="unknown rule"):
        benchmark.run("1y", "settings", rule_hash="no-such-rule")


# ---------------------------------------------------------------------------
# Review fixes: tri-state gates and inactive exit
# ---------------------------------------------------------------------------
def test_missing_exit_is_inactive_not_an_automatic_sell():
    spec = rules.example()
    spec.pop("exit")
    fn = rules.compile_rule(spec)
    full = {"rank": 0.95, "excess_5d": 0.02, "cost_rt": 0.01,
            "gold_trend": 0.01}
    assert fn(full)["action"] == "BUY"
    assert fn({"held_sessions": 3, **full})["action"] == "BUY"


def test_not_with_missing_metric_cannot_open_entry():
    spec = rules.example()
    spec["entry"] = {"not": {"metric": "cost_rt", "op": "gt",
                             "value": "max_cost"}}
    fn = rules.compile_rule(spec)
    ctx = {"rank": 0.95, "excess_5d": 0.02, "gold_trend": 0.01}
    out = fn(ctx)
    assert out["action"] == "HOLD"
    assert "missing:cost_rt" in out["reason"]


def test_all_and_any_propagate_unknown_instead_of_passing():
    spec = rules.example()
    spec["entry"] = {"all": [
        {"metric": "rank", "op": "gte", "value": "min_rank"},
        {"any": [{"metric": "cost_rt", "op": "gt", "value": "max_cost"},
                 {"metric": "held_sessions", "op": "gte", "value": 3}]},
    ]}
    fn = rules.compile_rule(spec)
    out = fn({"rank": 0.95, "excess_5d": 0.02, "gold_trend": 0.01})
    assert out["action"] == "HOLD"
    assert "missing:cost_rt" in out["reason"]
    assert "missing:held_sessions" in out["reason"]
