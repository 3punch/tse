"""Strategy-rule DSL — declarative, validated, auditable, no Python inside.

A rule describes *when* to enter/exit and how much of the book to expose. It is
JSON (or YAML serialising to the same dict). There is deliberately no `eval`,
`exec`, arbitrary expression string, import or callable in the spec: only a
small allowlist of numeric metrics, comparison operators and boolean
combinators. Anything unknown is a validation error, never silently ignored.

Every compiled rule carries its canonical spec so the caller can hash the rule
that ACTUALLY ran (mirroring scorer.rule_hash in the live engine). A user rule
is always `status="research"` / `verdict="UNVALIDATED"`.

Usage:
    python -m live.rules
"""

from __future__ import annotations

import copy
import hashlib
import json
import operator
import re
from collections.abc import Callable
from typing import Any

SCHEMA_VERSION = 1

ALLOWED_METRICS = frozenset({
    "score", "rank", "excess_5d", "mom5", "above_mean",
    "gold_trend", "held_sessions", "cost_rt", "vol", "excess_vs_gold",
})
ALLOWED_OPS = frozenset({"gt", "gte", "lt", "lte", "eq", "neq", "between"})
WEIGHT_MODES = frozenset({"top1", "equal", "proportional"})
SUPPORTED_WEIGHT_MODES = frozenset({"top1"})   # v1: be honest about the rest
FORGED_FIELDS = frozenset({"status", "verdict", "evidence", "source"})

TOP_KEYS = frozenset({
    "version", "id", "name", "name_fa", "description",
    "thresholds", "regime", "entry", "exit", "weights",
})
NODE_KEYS = frozenset({"all", "any", "not", "metric", "op", "value"})
LEAF_KEYS = frozenset({"metric", "op", "value"})
THRESHOLD_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
    "eq": operator.eq,
    "neq": operator.ne,
    "between": lambda v, bounds: bounds[0] <= v <= bounds[1],
}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _node(node: Any, thresholds: dict[str, float], path: str,
          errors: list[str]) -> None:
    if not isinstance(node, dict):
        errors.append(f"{path}: condition must be an object")
        return
    if not node:
        return                                   # empty = inactive/unknown, never True
    unknown = set(node) - NODE_KEYS
    if unknown:
        errors.append(f"{path}: unknown keys {sorted(unknown)}")
        return
    combinators = [k for k in ("all", "any", "not") if k in node]
    if combinators and (len(combinators) > 1 or set(node) - set(combinators)):
        errors.append(f"{path}: combine either one of all/any/not or a leaf")
        return

    if "all" in node or "any" in node:
        key = "all" if "all" in node else "any"
        children = node[key]
        if not isinstance(children, list) or not children:
            errors.append(f"{path}.{key}: must be a non-empty list")
            return
        for i, child in enumerate(children):
            _node(child, thresholds, f"{path}.{key}[{i}]", errors)
        return

    if "not" in node:
        _node(node["not"], thresholds, f"{path}.not", errors)
        return

    if not LEAF_KEYS <= set(node):
        errors.append(f"{path}: leaf needs metric, op and value")
        return
    metric, op, value = node["metric"], node["op"], node["value"]
    if metric not in ALLOWED_METRICS:
        errors.append(f"{path}: metric '{metric}' not allowed")
    if op not in ALLOWED_OPS:
        errors.append(f"{path}: operator '{op}' not allowed")
        return
    if isinstance(value, str):
        if value not in thresholds:
            errors.append(f"{path}: unknown threshold reference '{value}'")
    elif op == "between":
        if (not isinstance(value, list) or len(value) != 2
                or not all(_is_number(x) for x in value)
                or value[0] > value[1]):
            errors.append(f"{path}: between needs [low, high]")
    elif not _is_number(value):
        errors.append(f"{path}: value must be a number, a threshold name or [low,high]")


def validate(spec: Any) -> tuple[dict, list[str]]:
    """Return (normalised_spec, errors). Never mutates the caller's object."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return {}, ["spec must be an object"]
    unknown = set(spec) - TOP_KEYS
    if unknown:
        errors.append(f"unknown top-level keys {sorted(unknown)}")
    for f in FORGED_FIELDS & set(spec):
        errors.append(f"'{f}' may not be supplied by a user rule")
    if spec.get("version") != SCHEMA_VERSION:
        errors.append(f"version must be {SCHEMA_VERSION}")
    if not isinstance(spec.get("id"), str) or not ID_RE.match(str(spec.get("id", ""))):
        errors.append("id must match ^[A-Za-z0-9_-]{1,64}$")

    for k in ("name", "name_fa", "description"):
        if k in spec and not isinstance(spec[k], str):
            errors.append(f"{k} must be a string")

    raw_thr = spec.get("thresholds", {})
    thresholds: dict[str, float] = {}
    if not isinstance(raw_thr, dict):
        errors.append("thresholds must be an object")
    else:
        for k, v in raw_thr.items():
            if not isinstance(k, str) or not THRESHOLD_RE.match(k):
                errors.append(f"thresholds.{k}: invalid name")
            elif not _is_number(v):
                errors.append(f"thresholds.{k}: must be a number")
            else:
                thresholds[k] = float(v)

    for key in ("regime", "entry", "exit"):
        if key in spec:
            _node(spec[key], thresholds, key, errors)

    raw_w = spec.get("weights", {})
    weights: dict[str, Any] = {}
    if not isinstance(raw_w, dict):
        errors.append("weights must be an object")
    else:
        unknown_w = set(raw_w) - {"sleeve", "mode"}
        if unknown_w:
            errors.append(f"weights: unknown keys {sorted(unknown_w)}")
        if "sleeve" in raw_w:
            if not _is_number(raw_w["sleeve"]) or not 0 <= raw_w["sleeve"] <= 1:
                errors.append("weights.sleeve must be within [0, 1]")
            else:
                weights["sleeve"] = float(raw_w["sleeve"])
        mode = raw_w.get("mode", "top1")
        if mode not in WEIGHT_MODES:
            errors.append(f"weights.mode must be one of {sorted(WEIGHT_MODES)}")
        elif mode not in SUPPORTED_WEIGHT_MODES:
            errors.append(f"weights.mode='{mode}' is not supported in v1")
        else:
            weights["mode"] = mode

    if errors:
        return {}, errors

    norm = copy.deepcopy(spec)
    norm.setdefault("thresholds", {})
    for key in ("regime", "entry", "exit"):
        norm.setdefault(key, {})
    norm["weights"] = weights or {"mode": "top1"}
    return norm, []


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------
def rule_hash(spec: dict) -> str:
    """Canonical hash. Key order, whitespace and irrelevant fields cannot change it."""
    norm, errors = validate(spec)
    if errors:
        raise ValueError("; ".join(errors))
    canonical = json.dumps(norm, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    return "user-dsl-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def audit_descriptor(spec: dict) -> dict:
    """The only labels a user rule is allowed to carry."""
    norm, errors = validate(spec)
    if errors:
        raise ValueError("; ".join(errors))
    return {
        "id": norm["id"],
        "name": norm.get("name_fa") or norm.get("name") or norm["id"],
        "rule_hash": rule_hash(norm),
        "status": "research",
        "verdict": "UNVALIDATED",
        "source": "user-dsl",
    }


# ---------------------------------------------------------------------------
# Compilation — pure functions over a vetted numeric context
# ---------------------------------------------------------------------------
def _value(v: Any, thresholds: dict[str, float]) -> Any:
    if isinstance(v, str):
        return thresholds[v]
    if isinstance(v, list):
        return [float(x) for x in v]
    return float(v)


def _evaluate(node: dict, ctx: dict, thresholds: dict[str, float],
              reasons: list[str]) -> bool | None:
    """Tri-state evaluation: True, False, or None (unknown/unusable).

    Missing data must never be negated into a pass. An omitted/empty condition
    is also unknown here; `compile_rule` decides what that means for each of
    regime/entry/exit. An empty exit is inactive, not an always-on SELL.
    """
    if not node:
        reasons.append("empty-condition")
        return None
    if "all" in node:
        vals = [_evaluate(c, ctx, thresholds, reasons) for c in node["all"]]
        if any(v is False for v in vals):
            return False
        return None if any(v is None for v in vals) else True
    if "any" in node:
        vals = [_evaluate(c, ctx, thresholds, reasons) for c in node["any"]]
        if any(v is True for v in vals):
            return True
        return None if any(v is None for v in vals) else False
    if "not" in node:
        inner = _evaluate(node["not"], ctx, thresholds, reasons)
        if inner is None:
            return None
        return not inner

    metric = node["metric"]
    raw = ctx.get(metric)
    if raw is None or not _is_number(raw):
        reasons.append(f"missing:{metric}")
        return None
    try:
        return bool(_OPS[node["op"]](float(raw), _value(node["value"], thresholds)))
    except (KeyError, TypeError, ValueError):        # defensive: validated spec
        reasons.append(f"eval_error:{metric}")
        return None


def compile_rule(spec: dict) -> Callable[[dict], dict]:
    """Compile a validated spec into a pure ``context -> decision`` function.

    The returned callable has ``.spec`` (normalised) and ``.rule_hash`` attached
    so the caller can audit the exact rule that ran.
    """
    norm, errors = validate(spec)
    if errors:
        raise ValueError("; ".join(errors))
    thresholds = norm["thresholds"]

    def decide(context: dict) -> dict:
        reasons: list[str] = []

        # An omitted/empty exit is inactive. Only a definite True exits.
        if norm["exit"] and _evaluate(norm["exit"], context, thresholds, reasons) is True:
            return {"action": "SELL", "reason": "|".join(reasons) or "exit rule"}

        # Entry/regime gates require a definite True. None (missing/unknown)
        # is not silently converted into a pass by `not` or `any`.
        regime = _evaluate(norm["regime"], context, thresholds, reasons)
        entry = _evaluate(norm["entry"], context, thresholds, reasons)
        if regime is not True or entry is not True:
            return {"action": "HOLD", "reason": "|".join(reasons) or "entry closed"}
        return {"action": "BUY", "reason": "entry open"}

    decide.spec = norm                              # type: ignore[attr-defined]
    decide.rule_hash = rule_hash(norm)              # type: ignore[attr-defined]
    return decide


# ---------------------------------------------------------------------------
def example() -> dict:
    return {
        "version": 1,
        "id": "top1_mom_gate",
        "name": "Top-1 momentum with cost gate",
        "name_fa": "برترین مومنتوم با دروازهٔ هزینه",
        "description": "Enter the highest-ranked name only when its 5-session "
                       "excess clears a floor and the round-trip cost is acceptable.",
        "thresholds": {"min_excess": 0.005, "max_cost": 0.0125, "min_rank": 0.90},
        "regime": {"all": [{"metric": "gold_trend", "op": "gt", "value": 0}]},
        "entry": {"all": [
            {"metric": "rank", "op": "gte", "value": "min_rank"},
            {"metric": "excess_5d", "op": "gt", "value": "min_excess"},
            {"not": {"metric": "cost_rt", "op": "gt", "value": "max_cost"}},
        ]},
        "exit": {"any": [{"metric": "held_sessions", "op": "gte", "value": 3}]},
        "weights": {"sleeve": 0.30, "mode": "top1"},
    }


def main() -> None:
    s = example()
    _, errors = validate(s)
    f = compile_rule(s)
    print("valid:", not errors, "hash:", rule_hash(s))
    print("BUY  :", f({"rank": 0.95, "excess_5d": 0.02, "cost_rt": 0.0125,
                       "gold_trend": 0.01, "held_sessions": 0}))
    print("HOLD :", f({"rank": 0.50, "excess_5d": 0.02, "cost_rt": 0.0125,
                       "gold_trend": 0.01, "held_sessions": 0}))
    print("SELL :", f({"rank": 0.95, "excess_5d": 0.02, "cost_rt": 0.0125,
                       "gold_trend": 0.01, "held_sessions": 3}))


if __name__ == "__main__":
    main()
