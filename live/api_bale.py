"""HTTP surface for Bale Messenger bot linking and alert preferences."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from live import auth, bale

router = APIRouter()


def _uid(request: Request | None = None) -> str:
    return auth.current_user(request)["user_id"]


@router.get("/api/bale/status")
def api_bale_status(request: Request):
    return JSONResponse(bale.status(_uid(request)))


@router.post("/api/bale/link")
def api_bale_link(request: Request):
    return JSONResponse(bale.create_link(_uid(request)))


@router.post("/api/bale/prefs")
def api_bale_prefs(request: Request, payload: dict | None = None):
    body = payload or {}
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "invalid payload"},
                            status_code=422)
    return JSONResponse(bale.set_prefs(_uid(request), body))


@router.post("/api/bale/test")
def api_bale_test(request: Request):
    res = bale.send_test(_uid(request))
    code = 200 if res.get("ok") else 422
    return JSONResponse(res, status_code=code)


@router.post("/api/bale/disconnect")
def api_bale_disconnect(request: Request):
    return JSONResponse(bale.disconnect(_uid(request)))
