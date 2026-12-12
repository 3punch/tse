"""Append-only signal log for the arbitrage detector.

The scanner is stateless; this module is the memory. It writes one JSON line
per distinct scan, skips an identical repeat (so a UI refresh does not create
duplicates), and never overwrites history.

Default path: ``runtime_config/arbitrage_signals.jsonl``.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Tehran")
LOG_PATH = Path(os.environ.get(
    "TSE_ARBITRAGE_LOG", Path(__file__).resolve().parent.parent
    / "runtime_config" / "arbitrage_signals.jsonl"))


def _fingerprint(result: dict) -> str:
    body = json.dumps(result, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _last_line(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8") as fh:
            last = None
            for line in fh:
                if line.strip():
                    last = line
        return json.loads(last) if last else None
    except (OSError, ValueError):
        return None


def append(result: dict, path: Path | str | None = None, *,
           now: datetime | None = None) -> dict:
    """Append one scan unless it is byte-for-byte the previous scan."""
    p = Path(path) if path else LOG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    fp = _fingerprint(result)
    last = _last_line(p)
    if last and last.get("fingerprint") == fp:
        return {"ok": True, "appended": False, "duplicate": True,
                "path": str(p), "fingerprint": fp}
    now = now or datetime.now(TZ)
    record = {
        "logged_at": now.isoformat(timespec="seconds"),
        "fingerprint": fp,
        "generated_at": result.get("generated_at"),
        "ready": result.get("ready", False),
        "summary": result.get("summary", {}),
        "data_status": result.get("data_status", {}),
        "items": result.get("items", []),
    }
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"ok": True, "appended": True, "duplicate": False,
            "path": str(p), "fingerprint": fp}


def recent(path: Path | str | None = None, limit: int = 50) -> list[dict]:
    """Newest first. A corrupt line is skipped, not allowed to hide history."""
    p = Path(path) if path else LOG_PATH
    if not p.exists():
        return []
    rows: list[dict] = []
    try:
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return list(reversed(rows))[:max(1, min(int(limit), 1000))]
