"""Single-user dashboard profile: watchlist and beginner controls.

Stored outside the protected paper-trading DB, in runtime_config/. This module
never touches orders, scores, or the trading state; it only remembers what the
user wants to see next time.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone

from live.config import ROOT, UNIVERSE

PROFILE_PATH = ROOT / "runtime_config" / "dashboard_profile.json"
MAX_WATCHLIST = len(UNIVERSE)

_CONTROL_KEYS = ("goal", "horizon", "risk", "score", "complete", "show_halted",
                 "limit", "liquidity", "min_liquidity", "cost", "as_of")
_CONTROL_CHOICES = {
    "goal": {"calm", "balanced", "responsive"},
    "horizon": {"short", "medium", "long"},
    "risk": {"low", "medium", "high"},
    "score": {"easy", "normal", "strict"},
    "limit": {3, 5, 8},
    "liquidity": {"low", "medium", "high"},
    "min_liquidity": {0, 5_000_000_000, 10_000_000_000, 20_000_000_000},
    "cost": {"main", "stress"},
}


def _default() -> dict:
    return {"watchlist": [], "controls": {
        "goal": "balanced", "horizon": "medium", "risk": "medium",
        "score": "normal", "complete": True, "show_halted": False,
        "limit": 5, "liquidity": "medium", "min_liquidity": 0,
        "cost": "main", "as_of": None,
    }, "portfolio": [], "alerts": []}


def _clean_watchlist(value) -> tuple[list[str], list[str]]:
    if value is None:
        return [], []
    if isinstance(value, str):
        raw = value.replace("،", ",").split(",")
    elif isinstance(value, list):
        raw = value
    else:
        return [], ["watchlist: must be a list"]
    out, errors = [], []
    for item in raw:
        sym = str(item).strip()
        if not sym:
            continue
        if sym not in UNIVERSE:
            errors.append(f"watchlist: unknown symbol {sym}")
            continue
        if sym not in out:
            out.append(sym)
    if len(out) > MAX_WATCHLIST:
        errors.append("watchlist: too many symbols")
    return out, errors


def _clean_controls(value) -> tuple[dict, list[str]]:
    if value is None:
        return _default()["controls"], []
    if not isinstance(value, dict):
        return _default()["controls"], ["controls: must be an object"]
    controls = _default()["controls"]
    for key in _CONTROL_KEYS:
        if key in value and value[key] is not None:
            controls[key] = value[key]
    errors = []
    for key, allowed in _CONTROL_CHOICES.items():
        if controls.get(key) not in allowed:
            errors.append(f"{key}: invalid value")
    for key in ("complete", "show_halted"):
        if not isinstance(controls.get(key), bool):
            errors.append(f"{key}: must be boolean")
    as_of = controls.get("as_of")
    if as_of is not None and str(as_of).strip():
        stamp = str(as_of).strip().replace("-", "")
        if len(stamp) != 8 or not stamp.isdigit():
            errors.append("as_of: must be YYYYMMDD or null")
        else:
            controls["as_of"] = stamp
    else:
        controls["as_of"] = None
    return controls, errors


def _clean_portfolio(value) -> tuple[list[dict], list[str]]:
    if value is None:
        return [], []
    if not isinstance(value, list):
        return [], ["portfolio: must be a list"]
    out, errors = [], []
    for row in value:
        if not isinstance(row, dict):
            errors.append("portfolio: invalid row")
            continue
        sym = str(row.get("symbol") or "").strip()
        if sym not in UNIVERSE:
            errors.append(f"portfolio: unknown symbol {sym}")
            continue
        try:
            shares = float(row.get("shares") or 0)
            avg = float(row.get("avg_cost") or 0)
        except (TypeError, ValueError):
            errors.append("portfolio: numbers required")
            continue
        if shares <= 0 or avg < 0:
            errors.append("portfolio: invalid shares or avg_cost")
            continue
        out.append({"symbol": sym, "shares": shares, "avg_cost": avg,
                    "date": str(row.get("date") or "")[:10]})
    if len(out) > MAX_WATCHLIST:
        errors.append("portfolio: too many rows")
    return out, errors


def _clean_alerts(value) -> tuple[list[dict], list[str]]:
    if value is None:
        return [], []
    if not isinstance(value, list):
        return [], ["alerts: must be a list"]
    out, errors = [], []
    for row in value:
        if not isinstance(row, dict):
            errors.append("alerts: invalid row")
            continue
        sym = str(row.get("symbol") or "").strip()
        kind = str(row.get("kind") or "").strip()
        if sym not in UNIVERSE:
            errors.append(f"alerts: unknown symbol {sym}")
            continue
        if kind not in ("above", "below"):
            errors.append("alerts: kind must be above or below")
            continue
        try:
            target = float(row.get("value") or 0)
        except (TypeError, ValueError):
            errors.append("alerts: value must be a number")
            continue
        if target <= 0:
            errors.append("alerts: value must be positive")
            continue
        out.append({"symbol": sym, "kind": kind, "value": target,
                    "note": str(row.get("note") or "")[:120]})
    if len(out) > 30:
        errors.append("alerts: too many")
    return out, errors


def merge(cur: dict, patch: dict) -> tuple[dict, list[str]]:
    """Validate the sections in `patch` and leave the rest of `cur` untouched.

    A holding whose symbol later left the universe must neither block an edit to
    another section nor vanish because of one.
    """
    out, errors = {**_default(), **cur}, []
    for key, clean in (("watchlist", _clean_watchlist), ("controls", _clean_controls),
                       ("portfolio", _clean_portfolio), ("alerts", _clean_alerts)):
        if key in patch:
            out[key], bad = clean(patch[key])
            errors += bad
    return out, errors


def load_profile() -> dict:
    if not PROFILE_PATH.exists():
        return _default()
    try:
        raw = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default()
    watchlist, _ = _clean_watchlist(raw.get("watchlist"))
    controls, _ = _clean_controls(raw.get("controls"))
    portfolio, _ = _clean_portfolio(raw.get("portfolio"))
    alerts, _ = _clean_alerts(raw.get("alerts"))
    return {"watchlist": watchlist, "controls": controls,
            "portfolio": portfolio, "alerts": alerts}


_write_lock = threading.Lock()


def save_profile(payload: dict) -> tuple[dict, list[str]]:
    """Save the sections in `payload`; the ones it leaves out stay as they are."""
    if not isinstance(payload, dict):
        return _default(), ["payload: must be an object"]
    with _write_lock:
        profile, errors = merge(load_profile(), payload)
        if errors:
            return load_profile(), errors
        profile["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PROFILE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, PROFILE_PATH)
    return profile, []
