"""Authentication & session signing (single-user default + گام ۲ multi-user).

Auth is OFF by default for tests and local development. Compose turns it on
with TSE_AUTH_ENABLED=1. When TSE_MULTI_USER=1 (or TSE_ALLOW_REGISTER=1),
users can register and each registered user gets an isolated user_id and state
stored in runtime_config/users.db (live/user_store.py).
"""

from __future__ import annotations

import hmac
import os
import secrets
import time
from hashlib import sha256
from pathlib import Path

from live.config import ROOT

ENABLED = os.environ.get("TSE_AUTH_ENABLED", "0") == "1"
MULTI_USER = os.environ.get("TSE_MULTI_USER", "0") == "1"
ALLOW_REGISTER = os.environ.get(
    "TSE_ALLOW_REGISTER", "1" if MULTI_USER else "0") == "1"
USERNAME = os.environ.get("TSE_WEB_USER", "karbar")
PASSWORD = os.environ.get("TSE_WEB_PASSWORD", "bourse1405")
COOKIE = "tse_session"
TTL_S = 7 * 24 * 3600
SECRET_PATH = Path(
    os.environ.get("TSE_SESSION_SECRET_PATH",
                   ROOT / "runtime_config" / "session_secret"))


def _secret() -> bytes:
    try:
        if SECRET_PATH.exists():
            value = SECRET_PATH.read_text(encoding="utf-8").strip()
            if value:
                return value.encode("utf-8")
    except OSError:
        pass
    value = secrets.token_urlsafe(48)
    try:
        SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
        SECRET_PATH.write_text(value, encoding="utf-8")
    except OSError:
        pass
    return value.encode("utf-8")


_SECRET = _secret()


def check_credentials(username: str, password: str) -> bool:
    return (hmac.compare_digest(str(username or ""), USERNAME) and
            hmac.compare_digest(str(password or ""), PASSWORD))


def authenticate_login(username: str, password: str) -> dict | None:
    """Verify against SQLite user_store first (when multi-user or present),
    then fall back to the single env-configured user (`local`)."""
    from live import user_store

    if MULTI_USER or user_store.USERS_DB_PATH.exists():
        u = user_store.authenticate(username, password)
        if u is not None:
            return u
    if check_credentials(username, password):
        return {"id": "local", "username": USERNAME, "role": "admin"}
    return None


def make_token(user_id: str = "local", username: str | None = None) -> str:
    uid = str(user_id or "local").replace(":", "_")
    uname = str(username or USERNAME).replace(":", "_")
    payload = f"{int(time.time())}:{secrets.token_urlsafe(18)}:{uid}:{uname}"
    signature = hmac.new(_SECRET, payload.encode("utf-8"), sha256).hexdigest()
    return payload + "." + signature


def parse_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    payload, signature = token.rsplit(".", 1)
    expected = hmac.new(_SECRET, payload.encode("utf-8"), sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    parts = payload.split(":")
    try:
        issued = int(parts[0])
    except (TypeError, ValueError):
        return None
    age = int(time.time()) - issued
    if not (0 <= age <= TTL_S):
        return None
    uid = parts[2] if len(parts) >= 3 and parts[2] else "local"
    uname = parts[3] if len(parts) >= 4 and parts[3] else USERNAME
    return {"user_id": uid, "username": uname}


def valid_token(token: str | None) -> bool:
    return parse_token(token) is not None


def current_user(request) -> dict:
    """Resolve authenticated user info from a FastAPI Request (or mock)."""
    if not ENABLED:
        return {
            "user_id": "local",
            "username": USERNAME,
            "authenticated": True,
            "multi_user": MULTI_USER,
        }
    token = request.cookies.get(COOKIE) if request is not None else None
    parsed = parse_token(token)
    if parsed is None:
        return {
            "user_id": "local",
            "username": None,
            "authenticated": False,
            "multi_user": MULTI_USER,
        }
    return {
        "user_id": parsed["user_id"],
        "username": parsed["username"],
        "authenticated": True,
        "multi_user": MULTI_USER,
    }


def public_path(path: str) -> bool:
    if path.startswith("/static/"):
        return True
    return path in {"/login", "/api/auth/login", "/api/auth/register",
                    "/api/auth/status", "/api/health",
                    "/manifest.webmanifest", "/sw.js"}
