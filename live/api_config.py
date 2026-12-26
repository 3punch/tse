"""Settings, trading-mode toggle and the configuration audit view.

Extracted from live/api.py (2026-12-26 cleanup) so the settings-write path —
locking, confirmation phrase, audit chaining — can be read and tested as one
cohesive module. Behaviour is unchanged; routes, payloads and error shapes are
identical to the previous inline definitions.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import deque

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from live import audit, auth, benchmark, explain, strategies
from live.config import NEW_SYMBOLS, RESEARCH_UNIVERSE, UNIVERSE, product_universe

router = APIRouter()
ADMIN_ONLY = [Depends(auth.require_admin)]

# A2: the read-only audit view exposes only configuration-related A0 events.
CONFIG_AUDIT_TYPES = frozenset({
    "config.updated", "config.rejected", "config.legacy_ignored",
    "config.legacy_rejected", "config.settings_invalid", "config.write_failed",
})
AUDIT_VIEW_FIELDS = (
    "schema_version", "event_id", "timestamp_utc", "event_type", "actor",
    "source", "endpoint", "action", "target", "result", "reason", "severity",
    "previous_value", "new_value", "seq", "request_id",
)
AUDIT_DEFAULT_LIMIT = 50
AUDIT_MAX_LIMIT = 200
AUDIT_MAX_OFFSET = 10_000


def _invalid(errors: list[str]) -> JSONResponse:
    return JSONResponse({"ok": False, "errors": errors}, status_code=422)


@router.get("/api/config")
def api_config_get():
    c = strategies.catalogue()
    return JSONResponse({
        "settings": c["settings"],
        # Paper-trading state is deliberately not a tunable: it is reported
        # separately so the UI can render a dedicated control and can show the
        # phrase it must ask the operator to type.
        "trading": {
            "enabled": c["settings"][strategies.TRADING_KEY],
            "confirmation_phrase": strategies.TRADING_CONFIRM_PHRASE,
        },
        "tunables": explain.enriched_tunables(),
        "goals": strategies.GOALS,
        "universes": {
            "research": RESEARCH_UNIVERSE,
            "new": NEW_SYMBOLS,
            "live": UNIVERSE,
            # What the product can actually show: UNIVERSE plus everything with
            # a store on disk. `live` stays the frozen list so the UI does not
            # silently change meaning as data grows.
            "stored": product_universe(),
        },
        "frozen": c["frozen"],
        "context": c["context"],
    })


@router.post("/api/config/preview")
async def api_config_preview(payload: dict):
    """Replay the historical league with an unsaved parameter patch."""
    patch = payload.get("patch") or {}
    errors = []
    for key, value in patch.items():
        ok, why = strategies.validate(key, value)
        if not ok:
            errors.append(f"{key}: {why}")
    if errors:
        return JSONResponse({"ok": False, "errors": errors}, status_code=422)
    try:
        return JSONResponse(benchmark.preview_settings(
            patch, payload.get("window") or "all"))
    except ValueError as e:
        return JSONResponse({"ok": False, "errors": [str(e)]}, status_code=422)
    except Exception as e:                                        # noqa: BLE001
        return JSONResponse({"ok": False,
                             "error": f"{type(e).__name__}: {e}"},
                            status_code=500)


def _safe_config_errors(errors: list[str]) -> str:
    """Only allowlisted field names survive; no client-supplied keys or values."""
    allowed = set(strategies.TUNABLES) | {strategies.TRADING_KEY}
    parts = []
    for err in errors[:3]:
        key, sep, why = err.partition(": ")
        parts.append(f"{key}: {why[:80]}" if sep and key in allowed
                     else "invalid field")
    return "; ".join(parts)[:300]


def _config_audit(event_type: str, *, result: str, request_id: str,
                  changed: dict | None = None, reason: str = "",
                  failure: str = "", severity: str = "info") -> bool:
    """Append one configuration audit event; never raise into the config path.

    Only allowlisted tunable names and their safe scalar values are recorded;
    no request payload, header or credential can reach the event.
    """
    metadata: dict = {}
    if failure:
        metadata["failure_category"] = failure
    event = {
        "event_type": event_type,
        "actor": audit.local_actor(),
        "source": "api",
        "endpoint": "PUT /api/config",
        "action": "save",
        "target": "user_settings",
        "result": result,
        "severity": severity,
        "metadata": metadata,
        "request_id": request_id,
    }
    if changed:
        keys = sorted(k for k in changed if k in strategies.TUNABLES)
        if keys:
            metadata["changed_keys"] = keys[:64]
            event["previous_value"] = {k: changed[k][0] for k in keys}
            event["new_value"] = {k: changed[k][1] for k in keys}
    if reason:
        event["reason"] = reason
    try:
        audit.append_event(event)
        return True
    except Exception as exc:                                       # noqa: BLE001
        print(f"[audit] {event_type} not recorded: {type(exc).__name__}", flush=True)
        return False


@router.put("/api/config", dependencies=ADMIN_ONLY)
async def api_config_put(payload: dict):
    """Save ordinary tunables. This route can never move paper-trading state.

    A2 records the *actual* persisted diff (computed under the settings lock),
    not the requested payload. A rejected request stays rejected even if the
    audit sink is broken; an audited success claim is only emitted when the
    audit append actually succeeded.
    """
    request_id = uuid.uuid4().hex[:12]
    patch = payload or {}
    try:
        with strategies._SETTINGS_LOCK:
            before = strategies.load_settings()
            settings, errors, ignored = strategies.apply_settings_patch(patch)
    except Exception as exc:                                       # noqa: BLE001
        _config_audit("config.write_failed", result="failed",
                      request_id=request_id, reason=f"{type(exc).__name__}",
                      failure="settings_persistence", severity="critical")
        return JSONResponse({
            "ok": False, "errors": ["configuration could not be persisted"],
            "request_id": request_id}, status_code=500)

    after = dict(settings)
    changed = {k: (before.get(k), after.get(k)) for k in after
               if k in strategies.TUNABLES and before.get(k) != after.get(k)}
    warning: str | None = None

    if errors:
        legacy = strategies.TRADING_KEY in patch and any(
            e.startswith(f"{strategies.TRADING_KEY}:") for e in errors)
        event_type = "config.legacy_rejected" if legacy else "config.rejected"
        reason = ("legacy trading field would change state" if legacy
                  else _safe_config_errors(errors))
        if not _config_audit(event_type, result="rejected", request_id=request_id,
                             reason=reason, failure="validation",
                             severity="warning"):
            warning = "rejection could not be audited"
        response = {"ok": False, "errors": errors, "settings": settings}
        if warning:
            response["audit_warning"] = warning
        return JSONResponse(response, status_code=422)

    if ignored and not _config_audit("config.legacy_ignored", result="ignored",
                                     request_id=request_id,
                                     reason="legacy field repeated stored value"):
        warning = "ignored field could not be audited"
    if changed and not _config_audit("config.updated", result="success",
                                     request_id=request_id, changed=changed):
        warning = "settings persisted but change could not be audited"

    # The league is cached on the resolved params; a settings change must
    # invalidate it or the UI would keep showing the old result.
    benchmark.invalidate()
    response = {"ok": True, "settings": settings, "ignored": ignored}
    if warning:
        response["audit_warning"] = warning
    return response


def _bounded_int(raw: str | None, default: int, minimum: int, maximum: int) -> int:
    """Strict integer parse with safe normalisation; never trusts client sizes."""
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _scrub_reason(value: object) -> str:
    text = str(value)[:300]
    text = re.sub(r"[A-Za-z]:[\\/][^\s,;]+", "<path>", text)
    text = re.sub(r"(?<![\w])/(?:Users|home|app|tmp)/[^\s,;]+", "<path>", text)
    text = re.sub(r"(?i)\b(password|token|secret|api[_-]?key)\b\s*[:=]?\s*\S+",
                  r"\1=<redacted>", text)
    text = re.sub(r"\b[A-Za-z0-9]{12,}\b", "<redacted>", text)
    return text


def _audit_event_view(record: dict) -> dict | None:
    """Project one schema-valid configuration event, or skip it entirely."""
    if (not isinstance(record, dict)
            or record.get("event_type") not in CONFIG_AUDIT_TYPES):
        return None
    try:
        audit._validate_record(record, chained=True)
    except audit.AuditError:
        return None
    view = {k: record[k] for k in AUDIT_VIEW_FIELDS if k in record}
    if "reason" in view:
        view["reason"] = _scrub_reason(view["reason"])
    return view


@router.get("/api/audit/config")
def api_audit_config(limit: str | None = None, offset: str | None = None):
    """Read-only, bounded view of configuration audit events.

    Pagination: ``limit`` defaults to 50 and is clamped to 1..200; ``offset``
    defaults to 0 and is clamped to 0..10000, which also bounds the internal
    pagination window. Malformed integers fall back
    to the defaults. Events are newest-first; the audit path always comes from
    the trusted A0 resolver, never from request parameters.
    """
    page_limit = _bounded_int(limit, AUDIT_DEFAULT_LIMIT, 1, AUDIT_MAX_LIMIT)
    page_offset = _bounded_int(offset, 0, 0, AUDIT_MAX_OFFSET)
    target = audit.audit_path()
    checked = audit.verify(target)                 # read-only, no repair
    integrity = {
        "valid": checked.valid,
        "record_count": checked.record_count,
        "last_seq": checked.last_seq,
        "errors": list(checked.errors),
        "partial_tail": checked.partial_tail,
    }
    if not integrity["valid"] or not target.exists():
        return {"ok": True, "events": [], "limit": page_limit,
                "offset": page_offset, "total": 0, "audit_integrity": integrity}

    window: deque = deque(maxlen=page_offset + page_limit)
    total = 0
    try:
        with open(target, "rb") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                view = _audit_event_view(record)
                if view is None:
                    continue
                total += 1
                window.append(view)
    except OSError:
        return JSONResponse({"ok": False, "error": "audit log unavailable"},
                            status_code=500)

    newest_first = list(reversed(window))
    return {"ok": True,
            "events": newest_first[page_offset:page_offset + page_limit],
            "limit": page_limit, "offset": page_offset, "total": total,
            "audit_integrity": integrity}


def _trading_audit(event_type: str, *, result: str, previous: bool, requested: bool,
                   new: bool | None = None, changed: bool = False, reason: str = "",
                   failure: str = "", severity: str = "info",
                   request_id: str = "") -> bool:
    """Append one trading audit event; never raise into the trading path.

    `result` distinguishes an attempt ("observed") from a terminal outcome.
    Confirmation text is never passed here, so it cannot reach the audit file.
    Returns False when the sink is unavailable; callers decide the policy.
    """
    metadata: dict = {"requested": requested, "changed": changed}
    if failure:
        metadata["failure_category"] = failure
    event = {
        "event_type": event_type,
        "actor": audit.local_actor(),
        "source": "api",
        "action": "enable" if requested else "disable",
        "target": strategies.TRADING_KEY,
        "result": result,
        "severity": severity,
        "previous_value": previous,
        "new_value": requested if new is None else new,
        "metadata": metadata,
        "request_id": request_id,
    }
    if reason:
        event["reason"] = reason
    try:
        audit.append_event(event)
        return True
    except Exception as exc:                                       # noqa: BLE001
        # Report only the exception type: messages can contain paths.
        print(f"[audit] {event_type} not recorded: {type(exc).__name__}", flush=True)
        return False


@router.put("/api/config/trading", dependencies=ADMIN_ONLY)
async def api_config_trading(payload: dict):
    """Change paper-trading state. The only route that may move this flag.

    Enabling requires the exact confirmation phrase; disabling never does, so
    the safe direction is always available. The phrase is an
    accidental-activation control, NOT authentication: GET /api/config returns
    it, so any local client can read and replay it. Real access control on this
    endpoint is a separate, unimplemented concern.

    A1 audit policy: enable is fail-closed (attempt event before the settings
    write, rollback if the terminal event cannot be recorded); disable is
    fail-open (persist first, warn if the audit event fails). Event types and
    `result` values are deliberately separate: "observed" is an attempt,
    "success"/"failed"/"ignored"/"rejected"/"fail_closed" are terminal.
    """
    request_id = uuid.uuid4().hex[:12]

    def emit(event_type: str, **fields) -> bool:
        return _trading_audit(event_type, request_id=request_id, **fields)

    if not isinstance(payload, dict):
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=False,
             reason="payload must be an object", failure="invalid_payload",
             severity="warning")
        return _invalid(["payload must be an object"])

    enabled = payload.get("enabled")
    ok, why = strategies.validate_trading(enabled)
    if not ok:
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=False,
             reason="enabled must be a JSON boolean", failure="invalid_payload",
             severity="warning")
        return _invalid([f"enabled: {why}"])

    if enabled and payload.get("confirm") != strategies.TRADING_CONFIRM_PHRASE:
        emit("trading.rejected", result="rejected",
             previous=strategies.trading_enabled(), requested=True,
             reason="confirmation mismatch", failure="confirmation_mismatch",
             severity="warning")
        phrase = strategies.TRADING_CONFIRM_PHRASE
        return _invalid([f'confirm: type "{phrase}" to enable paper order booking'])

    # Keep the settings lock across the terminal audit event: the terminal
    # event and any rollback are then a compare-and-swap against other trading
    # requests. Lock order stays settings -> audit; A0 never takes this lock.
    warning: str | None = None
    with strategies._SETTINGS_LOCK:
        current = strategies.trading_enabled()
        if current == enabled:
            emit("trading.noop", result="ignored", previous=current,
                 requested=enabled, new=current, changed=False)
            return {"ok": True, "trading_enabled": current,
                    "previous": current, "changed": False}

        if enabled and not emit("trading.enabled", result="observed",
                                previous=current, requested=True, new=False,
                                reason="enable attempt"):
            return JSONResponse({
                "ok": False, "trading_enabled": False,
                "errors": ["enable blocked: audit precondition failed"],
                "request_id": request_id}, status_code=503)

        try:
            outcome = strategies.set_trading_enabled(enabled)
        except Exception as exc:                                   # noqa: BLE001
            emit("trading.enabled" if enabled else "trading.disabled",
                 result="failed", previous=current, requested=enabled,
                 new=current, reason=f"{type(exc).__name__}",
                 failure="settings_persistence", severity="critical")
            return JSONResponse({
                "ok": False, "trading_enabled": current,
                "errors": ["trading state could not be persisted"],
                "request_id": request_id}, status_code=500)

        event_type = "trading.enabled" if enabled else "trading.disabled"
        if not outcome["changed"]:
            emit("trading.noop", result="ignored", previous=outcome["previous"],
                 requested=enabled, new=outcome["current"], changed=False,
                 reason="state changed concurrently")
        elif not emit(event_type, result="success", previous=outcome["previous"],
                      requested=enabled, new=outcome["current"], changed=True,
                      severity="critical" if enabled else "warning"):
            if enabled:
                # Compare-and-swap rollback: only undo THIS request's write.
                observed = strategies.trading_enabled()
                still_enabled = observed is True
                if still_enabled:
                    strategies.set_trading_enabled(False)
                    final_state = False
                else:
                    final_state = observed
                emit("trading.rejected",
                     result="fail_closed" if still_enabled else "failed",
                     previous=outcome["previous"], requested=True,
                     new=final_state, failure="audit_terminal",
                     reason=("terminal audit event failed; rolled back"
                             if still_enabled else
                             "terminal audit event failed; state superseded"),
                     severity="critical")
                return JSONResponse({
                    "ok": False, "trading_enabled": final_state,
                    "errors": ["enable aborted: audit record could not be persisted"],
                    "request_id": request_id}, status_code=503)
            emit("audit.write_failed", result="failed", previous=True,
                 requested=False, new=False, failure="audit_append",
                 severity="critical")
            warning = "disable was persisted but its audit event failed"

    if outcome["changed"]:
        benchmark.invalidate()
    response = {"ok": True, "trading_enabled": outcome["current"],
                "previous": outcome["previous"], "changed": outcome["changed"]}
    if warning:
        response["audit_warning"] = warning
    return response
