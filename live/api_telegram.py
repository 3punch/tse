"""HTTP surface for Telegram Messenger bot linking and alert preferences."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from live import auth, telegram

router = APIRouter()


def _uid(request: Request | None = None) -> str:
    return auth.current_user(request)["user_id"]


@router.get("/api/telegram/status")
def api_telegram_status(request: Request):
    return JSONResponse(telegram.status(_uid(request)))


@router.post("/api/telegram/link")
def api_telegram_link(request: Request):
    return JSONResponse(telegram.create_link(_uid(request)))


@router.post("/api/telegram/prefs")
def api_telegram_prefs(request: Request, payload: dict | None = None):
    body = payload or {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "invalid payload"},
                            status_code=422)
    return JSONResponse(telegram.set_prefs(_uid(request), body))


@router.post("/api/telegram/test")
def api_telegram_test(request: Request):
    res = telegram.send_test(_uid(request))
    code = 200 if res.get("ok") else 422
    return JSONResponse(res, status_code=code)


@router.post("/api/telegram/disconnect")
def api_telegram_disconnect(request: Request):
    return JSONResponse(telegram.disconnect(_uid(request)))
