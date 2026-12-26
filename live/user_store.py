"""Per-user accounts and isolated state blobs in SQLite (گام ۲ / multi-user).

Kept separate from `paper.db` (the market and paper-trading book) so user
accounts, credentials, journals, notes, alerts, and profiles never risk
touching historical market data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from live.config import ROOT


def default_db_path() -> Path:
    return Path(os.environ.get(
        "TSE_USERS_DB_PATH", ROOT / "runtime_config" / "users.db"))


USERS_DB_PATH = default_db_path()

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


class UserError(ValueError):
    """Validation or account error with a user-facing Persian message."""


def _path(override: Path | str | None = None) -> Path:
    return Path(override) if override else USERS_DB_PATH


# Run DDL once per database per process inside a single BEGIN IMMEDIATE
# transaction. Running executescript on every connect raced concurrent writers
# and issued implicit commits/DDL locks on every request.
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY: set[str] = set()
_DB_LOCKS_GUARD = threading.Lock()
_DB_LOCKS: dict[str, threading.RLock] = {}


def _db_lock(path: Path | str | None) -> threading.RLock:
    """One re-entrant lock per database file inside this process.

    On Windows, closing any file handle releases overlapping byte-range locks
    for the whole process, which broke concurrent BEGIN IMMEDIATE writers with
    `attempt to write a readonly database`. Holding a per-path lock until the
    connection is fully closed keeps writers from opening/closing handles on
    top of each other; cross-process safety still comes from BEGIN IMMEDIATE.
    """
    key = os.path.normcase(str(_path(path).resolve()))
    with _DB_LOCKS_GUARD:
        lk = _DB_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _DB_LOCKS[key] = lk
        return lk

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user',
        session_version INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_blobs (
        user_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        data_json TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, kind)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS revoked_tokens (
        token_hash TEXT PRIMARY KEY,
        expires_at INTEGER NOT NULL
    )
    """,
)


def _init_schema(con: sqlite3.Connection) -> None:
    # WAL avoids creating/deleting rollback journal files on every transaction,
    # which intermittently raised SQLITE_READONLY on Windows under concurrency.
    con.execute("PRAGMA journal_mode=WAL").fetchone()
    con.execute("PRAGMA synchronous=NORMAL").fetchone()
    con.execute("BEGIN IMMEDIATE")
    try:
        for stmt in _SCHEMA_STATEMENTS:
            con.execute(stmt)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(users)").fetchall()}
        if "session_version" not in cols:
            con.execute(
                "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")
        con.commit()
    except Exception:
        con.rollback()
        raise


def _connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys = ON")
        key = os.path.normcase(str(p.resolve()))
        if key not in _SCHEMA_READY:
            with _SCHEMA_LOCK:
                if key not in _SCHEMA_READY:
                    _init_schema(con)
                    _SCHEMA_READY.add(key)
    except Exception:
        con.close()
        raise
    return con


def hash_password(password: str) -> str:
    raw = str(password or "")
    # Keep in sync with live/auth.py MIN_PASSWORD_LEN (raised 6 -> 12).
    if len(raw) < 12 or len(raw) > 128:
        raise UserError("رمز عبور باید بین ۱۲ تا ۱۲۸ کاراکتر باشد")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(raw.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    parts = str(stored or "").split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    candidate = hashlib.scrypt(
        str(password or "").encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return hmac.compare_digest(candidate, expected)


def normalize_username(username: Any) -> str:
    u = str(username or "").strip().lower()
    if not _USERNAME_RE.match(u):
        raise UserError(
            "نام کاربری باید ۳ تا ۳۲ کاراکتر انگلیسی، عدد، نقطه، خط تیره یا زیرخط باشد")
    return u


def create_user(username: str, password: str, *, role: str = "user",
                path: Path | str | None = None) -> dict:
    uname = normalize_username(username)
    pw_hash = hash_password(password)
    uid = f"u_{secrets.token_hex(8)}"
    now = datetime.now(UTC).isoformat(timespec="seconds")
    con = _connect(path)
    try:
        exists = con.execute(
            "SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone()
        if exists:
            raise UserError("این نام کاربری قبلاً ثبت شده است")
        con.execute(
            "INSERT INTO users(id, username, password_hash, role, created_at)"
            " VALUES (?,?,?,?,?)",
            (uid, uname, pw_hash, role, now),
        )
        con.commit()
    finally:
        con.close()
    return {"id": uid, "username": uname, "role": role, "created_at": now}


def authenticate(username: str, password: str, *,
                 path: Path | str | None = None) -> dict | None:
    uname = str(username or "").strip().lower()
    if not uname or not password:
        return None
    p = _path(path)
    if not p.exists():
        return None
    con = _connect(p)
    try:
        row = con.execute(
            "SELECT id, username, password_hash, role, session_version, created_at"
            " FROM users WHERE username = ?",
            (uname,)).fetchone()
    finally:
        con.close()
    if not row or not verify_password(password, row["password_hash"]):
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "session_version": int(row["session_version"] or 1),
        "created_at": row["created_at"],
    }


def get_session_version(user_id: str, *, path: Path | str | None = None) -> int | None:
    p = _path(path)
    if not p.exists():
        return None
    con = _connect(p)
    try:
        row = con.execute(
            "SELECT session_version FROM users WHERE id = ?",
            (str(user_id),)).fetchone()
    finally:
        con.close()
    return int(row["session_version"] or 1) if row else None


def bump_session_version(user_id: str, *, path: Path | str | None = None) -> int:
    con = _connect(path)
    try:
        con.execute(
            "UPDATE users SET session_version = COALESCE(session_version, 1) + 1"
            " WHERE id = ?",
            (str(user_id),))
        con.commit()
        row = con.execute(
            "SELECT session_version FROM users WHERE id = ?",
            (str(user_id),)).fetchone()
    finally:
        con.close()
    return int(row["session_version"] or 1) if row else 1


def change_password(user_id: str, new_password: str, *,
                    path: Path | str | None = None) -> int:
    pw_hash = hash_password(new_password)
    con = _connect(path)
    try:
        cur = con.execute(
            "UPDATE users SET password_hash = ?,"
            " session_version = COALESCE(session_version, 1) + 1"
            " WHERE id = ?",
            (pw_hash, str(user_id)))
        if cur.rowcount == 0:
            raise UserError("کاربر یافت نشد")
        con.commit()
        row = con.execute(
            "SELECT session_version FROM users WHERE id = ?",
            (str(user_id),)).fetchone()
    finally:
        con.close()
    return int(row["session_version"] or 1) if row else 1


def revoke_token_hash(token_hash: str, expires_at: int, *,
                      path: Path | str | None = None) -> None:
    now = int(datetime.now(UTC).timestamp())
    con = _connect(path)
    try:
        con.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now,))
        con.execute(
            "INSERT OR REPLACE INTO revoked_tokens(token_hash, expires_at) VALUES (?,?)",
            (str(token_hash), int(expires_at)),
        )
        con.commit()
    finally:
        con.close()


def is_token_hash_revoked(token_hash: str, *,
                          path: Path | str | None = None) -> bool:
    p = _path(path)
    if not p.exists():
        return False
    now = int(datetime.now(UTC).timestamp())
    con = _connect(p)
    try:
        row = con.execute(
            "SELECT 1 FROM revoked_tokens WHERE token_hash = ? AND expires_at >= ?",
            (str(token_hash), now)).fetchone()
    finally:
        con.close()
    return row is not None


def get_user(user_id: str, *, path: Path | str | None = None) -> dict | None:
    p = _path(path)
    if not p.exists():
        return None
    con = _connect(p)
    try:
        row = con.execute(
            "SELECT id, username, role, created_at FROM users WHERE id = ?",
            (str(user_id),)).fetchone()
    finally:
        con.close()
    return dict(row) if row else None


def set_role(username: str, role: str, *, path: Path | str | None = None) -> dict:
    """Make an account an admin, or an ordinary user again."""
    if role not in ("user", "admin"):
        raise UserError("نقش باید user یا admin باشد")
    uname = normalize_username(username)
    con = _connect(path)
    try:
        cur = con.execute("UPDATE users SET role = ? WHERE username = ?", (role, uname))
        con.commit()
    finally:
        con.close()
    if not cur.rowcount:
        raise UserError("کاربری با این نام نیست")
    return {"username": uname, "role": role}


def list_users(*, path: Path | str | None = None) -> list[dict]:
    p = _path(path)
    if not p.exists():
        return []
    con = _connect(p)
    try:
        rows = con.execute(
            "SELECT id, username, role, created_at FROM users"
            " ORDER BY created_at ASC").fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def load_blob(user_id: str, kind: str, default: dict,
              *, path: Path | str | None = None) -> dict:
    p = _path(path)
    if not p.exists():
        return json.loads(json.dumps(default))
    with _db_lock(p):
        con = _connect(p)
        try:
            row = con.execute(
                "SELECT data_json FROM user_blobs WHERE user_id = ? AND kind = ?",
                (str(user_id), str(kind))).fetchone()
        finally:
            con.close()
    if not row:
        return json.loads(json.dumps(default))
    try:
        parsed = json.loads(row["data_json"])
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    return json.loads(json.dumps(default))


def save_blob(user_id: str, kind: str, data: dict,
              *, path: Path | str | None = None) -> None:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    clean = {k: v for k, v in data.items() if k not in ("degraded", "path")}
    payload = json.dumps(clean, ensure_ascii=False)
    with _db_lock(path):
        con = _connect(path)
        try:
            con.execute(
                "INSERT INTO user_blobs(user_id, kind, data_json, updated_at)"
                " VALUES (?,?,?,?)"
                " ON CONFLICT(user_id, kind) DO UPDATE SET"
                " data_json = excluded.data_json, updated_at = excluded.updated_at",
                (str(user_id), str(kind), payload, now),
            )
            con.commit()
        finally:
            con.close()


def update_blob(user_id: str, kind: str, default: dict,
                change: Callable[[dict], tuple[dict | None, Any]],
                *, path: Path | str | None = None) -> tuple[dict, Any]:
    """Read, change and write one blob as a single transaction.

    `load_blob` followed by `save_blob` loses writes: two requests read the same
    version and the second save erases the first (measured: 12 concurrent journal
    entries, 1 stored). BEGIN IMMEDIATE takes the write lock *before* the read, so
    the next writer waits and then sees this one's result, across threads and
    processes alike.

    `change(data)` returns `(new_data, result)`; `new_data=None` means "nothing to
    save". If it raises, nothing is written. Keep it quick: other writers wait.
    """
    with _db_lock(path):
        con = _connect(path)
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT data_json FROM user_blobs WHERE user_id = ? AND kind = ?",
                (str(user_id), str(kind))).fetchone()
            data = None
            if row:
                try:
                    data = json.loads(row["data_json"])
                except ValueError:
                    pass
            if not isinstance(data, dict):
                data = json.loads(json.dumps(default))
            new, result = change(data)
            if new is None:
                con.rollback()
                return data, result
            clean = {k: v for k, v in new.items() if k not in ("degraded", "path")}
            con.execute(
                "INSERT INTO user_blobs(user_id, kind, data_json, updated_at)"
                " VALUES (?,?,?,?)"
                " ON CONFLICT(user_id, kind) DO UPDATE SET"
                " data_json = excluded.data_json, updated_at = excluded.updated_at",
                (str(user_id), str(kind), json.dumps(clean, ensure_ascii=False),
                 datetime.now(UTC).isoformat(timespec="seconds")))
            con.commit()
            return new, result
        finally:
            con.close()                   # an open transaction is rolled back
