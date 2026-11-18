"""Append-only registry of research configurations.

Every time we try a new signal, parameter set or execution rule, record it.
Without the full menu of trials, Deflated Sharpe / PBO and even a simple
"how many attempts were made" disclosure are impossible. This module is pure
bookkeeping: it never claims a result is profitable and never stores a verdict.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from live.config import ROOT

TRIAL_LOG = Path(os.environ.get(
    "TSE_TRIAL_LOG", ROOT / "reports" / "trial_registry.jsonl"))

_LOCK = threading.Lock()


def _json_safe(value: Any, path: str = "value") -> None:
    """Reject values that cannot be written as strict JSON."""
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f"{path}: keys must be strings")
            _json_safe(v, f"{path}.{k}")
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _json_safe(v, f"{path}[{i}]")
    elif isinstance(value, bool) or value is None or isinstance(value, str):
        return
    elif isinstance(value, (int, float)):
        import math
        if not math.isfinite(float(value)):
            raise ValueError(f"{path}: NaN/inf is not JSON compliant")
    else:
        raise TypeError(f"{path}: unsupported type {type(value).__name__}")


def record_trial(hypothesis: str, params: dict, metrics: dict, *,
                 source: str = "research", notes: str = "") -> dict:
    """Append one trial row and return it.

    `status` is forced to "research"; a caller cannot promote a trial to a
    validated finding by writing that field.
    """
    if not isinstance(hypothesis, str) or not 1 <= len(hypothesis) <= 500:
        raise ValueError("hypothesis must be 1..500 characters")
    if not isinstance(params, dict) or not isinstance(metrics, dict):
        raise TypeError("params and metrics must be objects")
    if not isinstance(source, str) or not 1 <= len(source) <= 80:
        raise ValueError("source must be 1..80 characters")
    if not isinstance(notes, str) or len(notes) > 1000:
        raise ValueError("notes must be at most 1000 characters")
    _json_safe(params, "params")
    _json_safe(metrics, "metrics")

    with _LOCK:
        TRIAL_LOG.parent.mkdir(parents=True, exist_ok=True)
        prior = count_trials()
        entry = {
            "id": uuid.uuid4().hex[:12],
            "ts": datetime.now(UTC).isoformat(),
            "trial_no": prior + 1,
            "status": "research",
            "source": source,
            "hypothesis": hypothesis,
            "params": params,
            "metrics": metrics,
            "notes": notes,
        }
        line = json.dumps(entry, ensure_ascii=False, allow_nan=False)
        with TRIAL_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return entry


def count_trials() -> int:
    if not TRIAL_LOG.exists():
        return 0
    with TRIAL_LOG.open("r", encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def read_trials(limit: int = 100) -> list[dict]:
    if not TRIAL_LOG.exists():
        return []
    limit = max(1, min(1000, int(limit)))
    out: list[dict] = []
    with TRIAL_LOG.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue                      # never fail the whole audit view
    return list(reversed(out))[:limit]
