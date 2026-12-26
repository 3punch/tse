"""Authentication & session signing (single-user default + گام ۲ multi-user).

Auth is OFF by default for tests and local development. Compose turns it on
with TSE_AUTH_ENABLED=1. When TSE_ALLOW_REGISTER=1, users can register and each
registered user gets an isolated user_id and state stored in
runtime_config/users.db (live/user_store.py).
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException, Request

from live.config import ROOT

ENABLED = os.environ.get("TSE_AUTH_ENABLED", "0") == "1"
MULTI_USER = os.environ.get("TSE_MULTI_USER", "0") == "1"
ALLOW_REGISTER = os.environ.get("TSE_ALLOW_REGISTER", "0") == "1"
ALLOW_LOCAL_ADMIN = os.environ.get("TSE_MULTI_USER_ALLOW_LOCAL_ADMIN", "0") == "1"
COOKIE_SECURE = os.environ.get("TSE_COOKIE_SECURE", "0") == "1"
USERNAME = os.environ.get("TSE_WEB_USER", "karbar")
PASSWORD = os.environ.get("TSE_WEB_PASSWORD", "")
# Raised from 6 to 12 (2026-12 review): existing deployments with a shorter
# TSE_WEB_PASSWORD fail closed at startup until the operator rotates it.
# Keep in sync with live/user_store.py password policy for registered users.
MIN_PASSWORD_LEN = 12
log = logging.getLogger(__name__)
INSECURE_PASSWORDS = frozenset({
    "", "bourse1405", "change_this_password", "CHANGE_THIS_PASSWORD",
})
COOKIE = "tse_session"
TTL_S = 7 * 24 * 3600
SECRET_PATH = Path(
    os.environ.get("TSE_SESSION_SECRET_PATH",
                   ROOT / "runtime_config" / "session_secret"))

_REVOKED_LOCK = threading.Lock()
_REVOKED_TOKENS: dict[str, int] = {}
_LOCAL_SESSION_VERSION = 1

_RATE_LOCK = threading.Lock()
_RATE_EVENTS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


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


def validate_runtime_config() -> None:
    """Fail closed at startup if auth is enabled without a strong password."""
    if not ENABLED or MULTI_USER:
        return
    pw = str(PASSWORD or "")
    if pw.strip() in INSECURE_PASSWORDS or len(pw) < MIN_PASSWORD_LEN:
        raise RuntimeError(
            f"TSE_WEB_PASSWORD must be set to a strong password "
            f"(min {MIN_PASSWORD_LEN} chars, "
            "not a default placeholder) when TSE_AUTH_ENABLED=1"
        )
    if not COOKIE_SECURE:
        log.warning(
            "TSE_COOKIE_SECURE=0: the session cookie will be sent over plain "
            "HTTP. Set TSE_COOKIE_SECURE=1 when serving over HTTPS (e.g. "
            "behind a TLS reverse proxy); keep 0 only for localhost HTTP."
        )


def cookie_secure(request=None) -> bool:
    if COOKIE_SECURE:
        return True
    if request is None:
        return False
    url = getattr(request, "url", None)
    if getattr(url, "scheme", "") == "https":
        return True
    headers = getattr(request, "headers", None) or {}
    xfp = str(headers.get("x-forwarded-proto", "")).split(",")[0].strip().lower()
    return xfp == "https"


def client_ip(request=None) -> str:
    if request is None:
        return "local"
    headers = getattr(request, "headers", None) or {}
    xff = str(headers.get("x-forwarded-for", "")).split(",")[0].strip()
    if xff:
        return xff
    client = getattr(request, "client", None)
    host = getattr(client, "host", None)
    return str(host) if host else "local"


def is_rate_limited(bucket: str, key: str, *, limit: int = 10,
                    window_s: float = 300.0) -> bool:
    now = time.monotonic()
    cutoff = now - window_s
    k = (bucket, key)
    with _RATE_LOCK:
        q = _RATE_EVENTS[k]
        while q and q[0] < cutoff:
            q.popleft()
        return len(q) >= limit


def record_rate_event(bucket: str, key: str, *, window_s: float = 300.0) -> None:
    now = time.monotonic()
    cutoff = now - window_s
    k = (bucket, key)
    with _RATE_LOCK:
        q = _RATE_EVENTS[k]
        while q and q[0] < cutoff:
            q.popleft()
        q.append(now)


def clear_rate_limit(bucket: str, key: str) -> None:
    with _RATE_LOCK:
        _RATE_EVENTS.pop((bucket, key), None)


def reset_rate_limits() -> None:
    with _RATE_LOCK:
        _RATE_EVENTS.clear()


def check_credentials(username: str, password: str) -> bool:
    pw = str(PASSWORD or "")
    if pw.strip() in INSECURE_PASSWORDS or len(pw) < MIN_PASSWORD_LEN:
        return False
    return (hmac.compare_digest(str(username or ""), USERNAME) and
            hmac.compare_digest(str(password or ""), pw))


def authenticate_login(username: str, password: str) -> dict | None:
    """Verify against SQLite user_store first (when multi-user or present),
    then fall back to the env-configured user (`local`) only when allowed."""
    from live import user_store

    if MULTI_USER or user_store.USERS_DB_PATH.exists():
        u = user_store.authenticate(username, password)
        if u is not None:
            return u
    if MULTI_USER and not ALLOW_LOCAL_ADMIN:
        return None
    if check_credentials(username, password):
        return {
            "id": "local",
            "username": USERNAME,
            "role": "admin",
            "session_version": _LOCAL_SESSION_VERSION,
        }
    return None


def _token_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def _prune_revoked(now: int) -> None:
    expired = [k for k, exp in _REVOKED_TOKENS.items() if exp < now]
    for k in expired:
        _REVOKED_TOKENS.pop(k, None)


def revoke_token(token: str | None) -> None:
    if not token or "." not in token:
        return
    parsed = parse_token(token)
    now = int(time.time())
    exp = now + TTL_S
    th = _token_hash(token)
    with _REVOKED_LOCK:
        _prune_revoked(now)
        _REVOKED_TOKENS[th] = exp
    if parsed and parsed.get("user_id") not in (None, "local"):
        from live import user_store
        if user_store.USERS_DB_PATH.exists():
            user_store.revoke_token_hash(th, exp)


def bump_local_session_version() -> int:
    global _LOCAL_SESSION_VERSION
    _LOCAL_SESSION_VERSION += 1
    return _LOCAL_SESSION_VERSION


def _is_revoked(token: str, uid: str) -> bool:
    now = int(time.time())
    th = _token_hash(token)
    with _REVOKED_LOCK:
        _prune_revoked(now)
        if th in _REVOKED_TOKENS:
            return True
    if uid != "local":
        from live import user_store
        if user_store.is_token_hash_revoked(th):
            return True
    return False


def make_token(user_id: str = "local", username: str | None = None,
               session_version: int | None = None) -> str:
    uid = str(user_id or "local").replace(":", "_")
    uname = str(username or USERNAME).replace(":", "_")
    if session_version is None:
        if uid == "local":
            sv = _LOCAL_SESSION_VERSION
        else:
            from live import user_store
            sv = user_store.get_session_version(uid) or 1
    else:
        sv = int(session_version)
    payload = f"{int(time.time())}:{secrets.token_urlsafe(18)}:{uid}:{uname}:{sv}"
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
    sv: int | None = None
    if len(parts) >= 5:
        try:
            sv = int(parts[4])
        except (TypeError, ValueError):
            return None
    if _is_revoked(token, uid):
        return None
    if uid == "local":
        if sv is not None and sv != _LOCAL_SESSION_VERSION:
            return None
    elif sv is not None:
        from live import user_store
        current_sv = user_store.get_session_version(uid)
        if current_sv is not None and sv != current_sv:
            return None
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


def is_admin(request) -> bool:
    """May this request change things every user shares?

    With auth off there is one person and they own the server. `local` is the
    operator from TSE_WEB_USER. A registered account needs `role = 'admin'`, read
    from the database each time so that taking the role away works at once.
    """
    if not ENABLED:
        return True
    user = current_user(request)
    if not user["authenticated"]:
        return False
    if user["user_id"] == "local":
        return True
    from live import user_store
    row = user_store.get_user(user["user_id"])
    return bool(row) and row.get("role") == "admin"


def require_admin(request: Request) -> None:
    """Route dependency for shared settings and server-wide jobs."""
    if not is_admin(request):
        raise HTTPException(status_code=403,
                            detail="این کار روی همهٔ کاربران اثر دارد و فقط برای مدیر سرور است")


def public_path(path: str) -> bool:
    return (
        path == "/login"
        or path == "/api/health"
        or path == "/api/auth/status"
        or path == "/api/auth/login"
        or path == "/api/auth/register"
        or path == "/api/auth/logout"
        or path.startswith("/static/")
        or path == "/favicon.ico"
    )
