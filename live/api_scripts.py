"""User-authored rules/scripts and the trials registry routes.

Extracted from live/api.py (2026-12-26 cleanup). All heavy modules are still
imported lazily inside the handlers so a broken artifact store or sandbox can
never stop the workbench from starting, exactly as before.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from live import auth, benchmark

router = APIRouter()


# ---------------------------------------------------------------------------
# User-authored rules and scripts. All modules are imported lazily so a broken
# artifact store or sandbox can never stop the workbench from starting.
# ---------------------------------------------------------------------------
_FORGED_FIELDS = ("status", "verdict", "evidence", "rule_hash", "source")


def _parse_spec(content: str, fmt: str) -> dict:
    if fmt == "yaml":
        import yaml
        spec = yaml.safe_load(content)
    else:
        spec = json.loads(content)
    if not isinstance(spec, dict):
        raise ValueError("rule content must be an object")  # noqa: TRY004 - API contract uses ValueError
    return spec


def _script_payload(payload: dict) -> tuple[dict, list[str]]:
    """Validate a save/validate payload. Returns (fields, errors)."""
    from live import rules
    from live.sandbox import scan_script

    if not isinstance(payload, dict):
        return {}, ["payload must be an object"]
    errors: list[str] = []
    bad = [k for k in _FORGED_FIELDS if k in payload]
    if bad:
        errors.append("forbidden fields: " + ", ".join(bad))

    fields = {
        "id": payload.get("id"),
        "kind": payload.get("kind"),
        "fmt": payload.get("fmt", "json"),
        "name": payload.get("name") or payload.get("id") or "",
        "content": payload.get("content"),
    }
    if fields["kind"] not in ("python", "dsl"):
        errors.append("kind must be 'python' or 'dsl'")
    if fields["fmt"] not in ("py", "json", "yaml"):
        errors.append("fmt must be 'py', 'json' or 'yaml'")
    if not isinstance(fields["content"], str) or not fields["content"].strip():
        errors.append("content must be a non-empty string")
    if not isinstance(fields["name"], str) or not 1 <= len(fields["name"]) <= 120:
        errors.append("name must be 1..120 characters")

    if not errors:
        if fields["kind"] == "dsl":
            try:
                spec = _parse_spec(fields["content"], fields["fmt"])
            except (ValueError, TypeError) as exc:
                errors.append(f"invalid rule JSON/YAML: {exc}")
            else:
                norm, errs = rules.validate(spec)
                errors.extend(errs)
                if not errs:
                    fields["normalized"] = norm
                    fields["rule_hash"] = rules.rule_hash(norm)
        else:
            errors.extend(scan_script(fields["content"]))
    return fields, errors


def _invalid(errors: list[str]) -> JSONResponse:
    return JSONResponse({"ok": False, "errors": errors}, status_code=422)


def _script_context() -> dict:
    """A small, JSON-safe context for a Python script -- never a path or DB."""
    panel, gold, _ = benchmark._data()
    last = panel["session_date"].max()
    sub = panel[panel["session_date"] == last]
    prices = {str(r.symbol): float(r.close) for r in sub.itertuples()}
    g = gold.dropna()
    return {"session": str(last.date()), "n_symbols": len(prices),
            "prices": prices, "gold_last": float(g.iloc[-1]) if len(g) else None}


@router.get("/api/scripts")
def api_scripts_list(request: Request):
    from live import artifacts
    uid = auth.current_user(request)["user_id"]
    return JSONResponse({
        "items": artifacts.list_artifacts(owner=uid),
        "audit_count": len(artifacts.read_audit(1000, owner=uid)),
        "example": "configs/example_rule.json",
    })


@router.post("/api/scripts/validate")
async def api_scripts_validate(payload: dict):
    fields, errors = _script_payload(payload)
    if errors:
        return _invalid(errors)
    return JSONResponse({
        "ok": True, "errors": [], "kind": fields["kind"],
        "rule_hash": fields.get("rule_hash"),
        "normalized": fields.get("normalized"),
    })


@router.post("/api/scripts/run")
async def api_scripts_run(request: Request, payload: dict):
    """Run a saved artifact (id) or inline source, then append one audit row."""
    from live import artifacts
    from live.sandbox import run as sandbox_run

    if not isinstance(payload, dict):
        return _invalid(["payload must be an object"])
    uid = auth.current_user(request)["user_id"]
    # A saved artifact is referenced by id only. If the editor sent inline
    # content, run that instead even when an id happens to be present.
    aid = payload.get("id") if not payload.get("content") else None
    window = str(payload.get("window", "all"))
    preset = str(payload.get("preset", "settings"))
    if window not in benchmark.WINDOWS or preset not in ("settings", "frozen"):
        return JSONResponse({"ok": False, "error": "invalid window or preset"},
                            status_code=400)

    if aid:
        art = artifacts.get_artifact(str(aid), owner=uid)
        if art is None:
            return JSONResponse({"ok": False, "error": f"unknown script: {aid}"},
                                status_code=400)
        kind, content, fmt = art["kind"], art["content"], art["fmt"]
        name, rh = art.get("name"), art.get("rule_hash")
    else:
        fields, errors = _script_payload(payload)
        if errors:
            return _invalid(errors)
        art = {"id": "inline", "kind": fields["kind"],
               "name": fields["name"], "rule_hash": fields.get("rule_hash")}
        kind, content, fmt = fields["kind"], fields["content"], fields["fmt"]
        name, rh = fields["name"], fields.get("rule_hash")

    summary: dict = {}
    try:
        if kind == "dsl":
            spec = _parse_spec(content, fmt)
            out = benchmark.run_spec(spec, window, preset)
            arm = next(a for a in out["arms"] if a["id"] == "user_rule")
            rh = arm["rule_hash"]
            summary = {k: arm[k] for k in (
                "terminal_gold_wealth", "cagr_vs_gold", "max_drawdown",
                "hit_rate", "trades", "cost_paid")}
            result = {"verdict": "UNVALIDATED", "arm": summary,
                      "window": out["window"], "params": out["params"]}
            ok = True
        else:
            result = sandbox_run(content, context=_script_context())
            ok = bool(result.get("ok"))
            summary = {"result_type": type(result.get("result")).__name__,
                       "stdout_chars": len(result.get("stdout") or ""),
                       "error_type": (result.get("error") or {}).get("type")}
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    except Exception as exc:                                      # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(exc).__name__}: {exc}"},
                            status_code=500)

    entry = artifacts.append_audit({
        "artifact_id": art.get("id"), "kind": kind, "name": name,
        "rule_hash": rh, "ok": ok, "window": window, "preset": preset,
        "metrics_summary": summary,
    }, owner=uid)
    return JSONResponse({"ok": True, "kind": kind, "rule_hash": rh,
                         "artifact_id": art.get("id"),
                         "result": result, "audit": entry})


@router.get("/api/scripts/audit")
def api_scripts_audit(request: Request, limit: int = 100):
    from live import artifacts
    uid = auth.current_user(request)["user_id"]
    return JSONResponse({"items": artifacts.read_audit(min(1000, max(1, limit)), owner=uid)})


@router.get("/api/trials")
def api_trials(limit: int = 100):
    """Read-only view of the research trial registry."""
    from live import trials
    return JSONResponse({"count": trials.count_trials(),
                         "items": trials.read_trials(limit)})


@router.get("/api/scripts/{aid}")
def api_scripts_get(request: Request, aid: str):
    from live import artifacts
    art = artifacts.get_artifact(aid, owner=auth.current_user(request)["user_id"])
    if art is None:
        return JSONResponse({"error": f"unknown script: {aid}"}, status_code=404)
    return JSONResponse(art)


@router.post("/api/scripts")
async def api_scripts_save(request: Request, payload: dict):
    """Save under the caller's own ids. A taken id needs `overwrite: true`."""
    from live import artifacts
    fields, errors = _script_payload(payload)
    if not errors and not fields["id"]:
        errors = ["شناسه لازم است"]
    if errors:
        return _invalid(errors)
    try:
        meta = artifacts.put_artifact(
            str(fields["id"]), fields["kind"], fields["name"],
            fields["content"], fields["fmt"],
            rule_hash=fields.get("rule_hash"),
            owner=auth.current_user(request)["user_id"],
            overwrite=payload.get("overwrite") is True)
    except artifacts.ArtifactExists:
        return JSONResponse({"ok": False, "exists": True,
                             "errors": ["قاعده ای با این شناسه داری"]}, status_code=409)
    except ValueError as exc:
        return _invalid([str(exc)])
    return JSONResponse({"ok": True, "artifact": meta})


@router.delete("/api/scripts/{aid}")
def api_scripts_delete(request: Request, aid: str):
    from live import artifacts
    if not artifacts.delete_artifact(aid, owner=auth.current_user(request)["user_id"]):
        return JSONResponse({"error": f"unknown script: {aid}"}, status_code=404)
    return JSONResponse({"ok": True, "id": aid})
