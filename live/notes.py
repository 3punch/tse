"""User notes attached to symbols, headlines, decisions or nothing in particular.

This is deliberately separate from the decision journal. The journal records a
claim that will later be measured against prices; a note is reasoning, context
and unfinished thought. Mixing them would either pollute the audit trail or
force the user to write a defensible thesis for every partial observation.

Storage rules follow the journal: one JSON file, atomic replace, corrupt file
degrades to empty with a visible flag, and no import from the trading engine.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from live.config import ROOT

NOTES_PATH = Path(os.environ.get(
    "TSE_NOTES_PATH", ROOT / "runtime_config" / "notes.json"))

SCOPES = {
    "general": "عمومی",
    "symbol": "نماد",
    "news": "خبر",
    "decision": "تصمیم",
}

MAX_TAGS = 12
MAX_TAG_LEN = 40
MAX_BODY = 8000


class NotesError(ValueError):
    """A rejected note, with a message meant for the user, in Persian."""


def load(path: Path | str | None = None) -> dict:
    p = Path(path) if path else NOTES_PATH
    empty = {"version": 1, "notes": [], "degraded": False, "path": str(p)}
    if not p.exists():
        return empty
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**empty, "degraded": True}
    if not isinstance(data, dict) or not isinstance(data.get("notes"), list):
        return {**empty, "degraded": True}
    data.setdefault("version", 1)
    data["degraded"] = False
    data["path"] = str(p)
    return data


def _atomic_write(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in data.items() if k not in ("degraded", "path")}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".json.tmp")
    os.close(fd)
    try:
        Path(tmp).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(data: dict, path: Path | str | None = None) -> dict:
    p = Path(path) if path else NOTES_PATH
    _atomic_write(data, p)
    return {"ok": True, "count": len(data.get("notes") or []), "path": str(p)}


def _tags(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        parts = raw.replace("،", ",").split(",")
    elif isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        raise NotesError("برچسبها باید فهرست یا متن جداشده با کاما باشند")
    out: list[str] = []
    for part in parts:
        tag = str(part).strip().lstrip("#").strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LEN:
            raise NotesError(f"هر برچسب حداکثر {MAX_TAG_LEN} نویسه است")
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise NotesError(f"حداکثر {MAX_TAGS} برچسب مجاز است")
    return out


def validate(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise NotesError("ورودی باید یک شیء باشد")
    scope = str(raw.get("scope") or "general").strip()
    if scope not in SCOPES:
        raise NotesError("نوع یادداشت شناخته شده نیست")
    target = str(raw.get("target") or "").strip()[:200]
    if scope != "general" and not target:
        raise NotesError("برای این نوع یادداشت، هدف لازم است")
    title = str(raw.get("title") or "").strip()[:120]
    if not title:
        title = target or SCOPES[scope]
    body = str(raw.get("body") or "").strip()
    if not body:
        raise NotesError("متن یادداشت لازم است")
    if len(body) > MAX_BODY:
        raise NotesError(f"یادداشت حداکثر {MAX_BODY} نویسه است")
    stamp = datetime.now().isoformat(timespec="seconds")
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex[:12]),
        "scope": scope,
        "target": target,
        "target_label": str(raw.get("target_label") or target).strip()[:300],
        "title": title,
        "body": body,
        "tags": _tags(raw.get("tags")),
        "pinned": bool(raw.get("pinned")),
        "created_at": str(raw.get("created_at") or stamp),
        "updated_at": stamp,
    }


def add(data: dict, raw: dict) -> tuple[dict, dict]:
    note = validate(raw)
    notes = [n for n in (data.get("notes") or []) if n.get("id") != note["id"]]
    notes.append(note)
    return {**data, "notes": notes}, note


def update(data: dict, note_id: str, raw: dict) -> tuple[dict, dict]:
    notes = list(data.get("notes") or [])
    old = next((n for n in notes if n.get("id") == note_id), None)
    if old is None:
        raise NotesError("یادداشتی با این شناسه نیست")
    merged = {**old, **{k: v for k, v in raw.items() if v is not None}}
    note = validate(merged)
    note["id"] = note_id
    note["created_at"] = old.get("created_at") or note["created_at"]
    notes = [note if n.get("id") == note_id else n for n in notes]
    return {**data, "notes": notes}, note


def delete(data: dict, note_id: str) -> tuple[dict, bool]:
    notes = list(data.get("notes") or [])
    kept = [n for n in notes if n.get("id") != note_id]
    if len(kept) == len(notes):
        return data, False
    return {**data, "notes": kept}, True


def query(data: dict, *, q: str = "", scope: str = "", tag: str = "",
          target: str = "", limit: int = 500) -> list[dict]:
    needle = str(q or "").strip().lower()
    wanted_scope = str(scope or "").strip()
    wanted_tag = str(tag or "").strip()
    wanted_target = str(target or "").strip()
    out = []
    for n in data.get("notes") or []:
        if wanted_scope and n.get("scope") != wanted_scope:
            continue
        if wanted_tag and wanted_tag not in (n.get("tags") or []):
            continue
        if wanted_target and n.get("target") != wanted_target:
            continue
        if needle:
            hay = " ".join(str(n.get(k) or "") for k in
                           ("title", "body", "target", "target_label")) + " " + \
                  " ".join(str(t) for t in (n.get("tags") or []))
            if needle not in hay.lower():
                continue
        out.append(n)
    out.sort(key=lambda n: (bool(n.get("pinned")), str(n.get("updated_at") or "")),
             reverse=True)
    return out[:max(1, min(int(limit), 2000))]


def summary(data: dict) -> dict:
    notes = data.get("notes") or []
    by_scope = {key: 0 for key in SCOPES}
    tags: dict[str, int] = {}
    for n in notes:
        scope = n.get("scope")
        if scope in by_scope:
            by_scope[scope] += 1
        for tag in n.get("tags") or []:
            tags[tag] = tags.get(tag, 0) + 1
    return {
        "total": len(notes),
        "pinned": sum(1 for n in notes if n.get("pinned")),
        "by_scope": by_scope,
        "top_tags": sorted(tags.items(), key=lambda x: (-x[1], x[0]))[:12],
        "notice": "یادداشت ها فقط متناند و وارد معامله یا امتیازدهی نمیشوند.",
    }
