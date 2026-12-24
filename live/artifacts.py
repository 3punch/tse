"""Storage for user-authored DSL rules and Python scripts, plus an audit log.

This module exists to keep one invariant easy to audit: a user artifact is
**research material**, never a validated strategy. Every descriptor produced
here carries `status="research"` and `verdict="UNVALIDATED"`; callers cannot
override that through the API.

Artifacts are stored as one JSON file per id under `configs/user_artifacts/`
(env override `TSE_ARTIFACTS_DIR`). The audit log is append-only JSONL under
`reports/user_scripts/audit.jsonl` (env override `TSE_AUDIT_LOG`). Neither path
is inside `data/`, which is mounted read-only in Docker.

Usage:
    python -m live.artifacts
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from live.config import ARTIFACTS_DIR, AUDIT_LOG, MAX_SCRIPT_BYTES

SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ALLOWED_KINDS = ("python", "dsl")
ALLOWED_FMTS = ("py", "json", "yaml")
FORGED_FIELDS = ("status", "verdict", "evidence", "source")

_write_lock = threading.Lock()


def _root() -> Path:
    return Path(os.environ.get("TSE_ARTIFACTS_DIR", str(ARTIFACTS_DIR)))


def _audit_path() -> Path:
    return Path(os.environ.get("TSE_AUDIT_LOG", str(AUDIT_LOG)))


def _check_id(aid: str) -> str:
    if not isinstance(aid, str) or not SLUG_RE.match(aid):
        raise ValueError("id must match ^[A-Za-z0-9_-]{1,64}$")
    return aid


def _check_content(content: str) -> str:
    if not isinstance(content, str):
        raise ValueError("content must be a string")  # noqa: TRY004 - API contract uses ValueError
    if len(content.encode("utf-8")) > MAX_SCRIPT_BYTES:
        raise ValueError(f"content exceeds {MAX_SCRIPT_BYTES} bytes")
    return content


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _kind(kind: str) -> str:
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"kind must be one of {ALLOWED_KINDS}")
    return kind


def _fmt(fmt: str) -> str:
    if fmt not in ALLOWED_FMTS:
        raise ValueError(f"fmt must be one of {ALLOWED_FMTS}")
    return fmt


def _dir(owner: str) -> Path:
    """`local` keeps the original folder; every registered user gets their own."""
    if owner == "local":
        return _root()
    if not isinstance(owner, str) or not SLUG_RE.match(owner):
        raise ValueError("invalid owner")
    return _root() / "users" / owner


def _path(aid: str, owner: str = "local") -> Path:
    return _dir(owner) / f"{aid}.json"


class ArtifactExists(ValueError):
    """The id is taken and the caller did not ask to replace it."""


def list_artifacts(kind: str | None = None, *, owner: str = "local") -> list[dict]:
    """Return one owner's metadata (without content) sorted by id."""
    root = _dir(owner)
    if not root.exists():
        return []
    if kind is not None:
        _kind(kind)
    out = []
    for p in sorted(root.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue                       # never let a corrupt file break the UI
        if kind is None or d.get("kind") == kind:
            out.append({k: v for k, v in d.items() if k != "content"})
    return out


def get_artifact(aid: str, *, owner: str = "local") -> dict | None:
    p = _path(_check_id(aid), owner)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def find_by_hash(rule_hash: str) -> dict | None:
    """Find an artifact by its canonical rule hash (or by its id)."""
    hit = get_artifact(rule_hash)
    if hit is not None:
        return hit
    for a in list_artifacts():
        if a.get("rule_hash") == rule_hash:
            return get_artifact(a["id"])
    return None


def put_artifact(aid: str, kind: str, name: str, content: str, fmt: str,
                 *, rule_hash: str | None = None, owner: str = "local",
                 overwrite: bool = True) -> dict:
    """Create or replace an artifact atomically. Never accepts a status field.

    With `overwrite=False` a taken id raises `ArtifactExists`.
    """
    aid = _check_id(aid)
    kind = _kind(kind)
    fmt = _fmt(fmt)
    content = _check_content(content)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("name must be 1..120 characters")

    path = _path(aid, owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = get_artifact(aid, owner=owner)
    now = datetime.now().isoformat(timespec="seconds")
    digest = _content_hash(content)
    record = {
        "id": aid,
        "kind": kind,
        "name": name.strip(),
        "fmt": fmt,
        "content": content,
        "content_sha256": digest,
        # The canonical DSL hash may differ from the content hash (key order is
        # normalised). API calls that validate a DSL pass the canonical value.
        "rule_hash": rule_hash or f"user-{kind}-{digest[:16]}",
        "status": "research",
        "verdict": "UNVALIDATED",
        "created_at": existing["created_at"] if existing else now,
        "updated_at": now,
    }
    tmp = path.parent / f".{aid}.{os.getpid()}.tmp"
    with _write_lock:
        if path.exists() and not overwrite:
            raise ArtifactExists(f"id already exists: {aid}")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    return {k: v for k, v in record.items() if k != "content"}


def delete_artifact(aid: str, *, owner: str = "local") -> bool:
    p = _path(_check_id(aid), owner)
    if not p.exists():
        return False
    p.unlink()
    return True


def audit_descriptor(artifact: dict, rule_hash: str) -> dict:
    """Force the honest labels onto a run result."""
    if not isinstance(artifact, dict):
        raise ValueError("artifact must be a dict")  # noqa: TRY004 - API contract uses ValueError
    return {
        "artifact_id": artifact.get("id"),
        "kind": artifact.get("kind"),
        "name": artifact.get("name"),
        "rule_hash": rule_hash,
        "status": "research",
        "verdict": "UNVALIDATED",
        "source": "user-artifact",
    }


def append_audit(entry: dict, *, owner: str = "local") -> dict:
    """Append one audit line. Status/verdict cannot be forged by the caller."""
    if not isinstance(entry, dict):
        raise ValueError("entry must be a dict")  # noqa: TRY004 - API contract uses ValueError
    clean = {k: v for k, v in entry.items() if k not in FORGED_FIELDS}
    clean.update({
        "status": "research",
        "verdict": "UNVALIDATED",
        "owner": owner,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    })
    clean.setdefault("ok", bool(entry.get("ok")))
    path = _audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _write_lock, path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(clean, ensure_ascii=False, default=str) + "\n")
    return clean


def read_audit(limit: int = 100, *, owner: str = "local") -> list[dict]:
    """One owner's entries, most recent first. Lines without an owner are `local`."""
    path = _audit_path()
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("owner", "local") == owner:
            out.append(row)
            if len(out) >= max(1, int(limit)):
                break
    return out


def main() -> None:
    print(f"artifacts: {_root()} ({len(list_artifacts())} items)")
    print(f"audit:     {_audit_path()} ({len(read_audit(1000))} entries)")


if __name__ == "__main__":
    main()
