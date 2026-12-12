"""Optional single-user password login for the product UI.

Auth is OFF by default for tests and local development. Compose turns it on
with TSE_AUTH_ENABLED=1. There is no database and no user list: one username
and one password come from environment variables. Session cookies are signed
with a persistent local secret so they survive a container restart.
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
USERNAME = os.environ.get("TSE_WEB_USER", "karbar")
PASSWORD = os.environ.get("TSE_WEB_PASSWORD", "bourse1405")
COOKIE = "tse_session"
TTL_S = 7 * 24 * 3600
# Env-overridable so the test suite can point it at tmp_path. Importing this
# module used to write a secret into runtime_config/ as a side effect, which the
# test safety guard correctly refuses — every test module that imports the API
# therefore failed at collection time.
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


def make_token() -> str:
    payload = str(int(time.time())) + ":" + secrets.token_urlsafe(18)
    signature = hmac.new(_SECRET, payload.encode("utf-8"), sha256).hexdigest()
    return payload + "." + signature


def valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    payload, signature = token.rsplit(".", 1)
    expected = hmac.new(_SECRET, payload.encode("utf-8"), sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    try:
        issued = int(payload.split(":", 1)[0])
    except (TypeError, ValueError):
        return False
    age = int(time.time()) - issued
    return 0 <= age <= TTL_S


def public_path(path: str) -> bool:
    if path.startswith("/static/"):
        return True
    return path in {"/login", "/api/auth/login", "/api/auth/status",
                    "/api/health", "/manifest.webmanifest", "/sw.js"}
