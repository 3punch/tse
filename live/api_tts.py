"""Persian voice routes: text-to-speech audio and a spoken market/watchlist brief."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from live import api_features as AF
from live import auth, tts, user_store

router = APIRouter()


def _require_user(request: Request) -> dict:
    user = auth.current_user(request)
    if auth.ENABLED and not user["authenticated"]:
        raise HTTPException(status_code=401, detail="ابتدا وارد حساب کاربری شوید")
    return user


def _user_watchlist(uid: str) -> list[str]:
    if uid == "local":
        return AF._load_watchlist()
    blob = user_store.load_blob(uid, "watchlist", {"symbols": []})
    return [str(s) for s in (blob.get("symbols") or []) if s]


def _market_regime() -> dict[str, Any]:
    from live import macro_regime
    return macro_regime.detect_market_regime()


def _watchlist_rows(symbols: list[str]) -> list[list]:
    from live import data_copilot
    if not symbols:
        return []
    out = data_copilot._tool_watchlist_digest(watchlist=symbols[:10])
    return out.get("rows") or []


def build_briefing_text(uid: str) -> str:
    """Compose a short, natural Persian spoken summary (not a raw table)."""
    parts = ["سلام. این خلاصهٔ صوتی وضعیت بازار و واچ‌لیست شماست."]

    try:
        reg = _market_regime() or {}
        cur = reg.get("current") or {}
        label = cur.get("label") or "نامشخص"
        bp = cur.get("breadth_pct")
        if bp is not None and bp != "—":
            parts.append(f"فاز فعلی بازار {label} است و حدود {round(float(bp))} درصد نمادها در وضعیت مثبت هستند.")
        else:
            parts.append(f"فاز فعلی بازار {label} ارزیابی می‌شود.")
    except Exception:  # noqa: BLE001
        parts.append("اطلاعات فاز کلی بازار فعلاً در دسترس نیست.")

    try:
        watch = _user_watchlist(uid)
        rows = _watchlist_rows(watch) if watch else []
        if rows:
            up = sum(1 for r in rows if float(r[2] or 0) > 0)
            down = sum(1 for r in rows if float(r[2] or 0) < 0)
            parts.append(
                f"در واچ‌لیست شما {len(rows)} نماد بررسی شد؛ {up} نماد مثبت و {down} نماد منفی است."
            )
            ranked = sorted(rows, key=lambda r: abs(float(r[2] or 0)), reverse=True)[:5]
            bits = []
            for sym, _close, chg, _vol in ranked:
                val = abs(round(float(chg or 0), 2))
                side = "مثبت" if float(chg or 0) >= 0 else "منفی"
                bits.append(f"{sym} با تغییر {side} {val} درصد")
            parts.append("بیشترین نوسان‌ها: " + "، ".join(bits) + ".")
        else:
            parts.append("واچ‌لیست شما فعلاً خالی است یا دادهٔ قیمتی تازه‌ای برای آن ثبت نشده است.")
    except Exception:  # noqa: BLE001
        parts.append("اطلاعات واچ‌لیست فعلاً در دسترس نیست.")

    parts.append("این خلاصه صرفاً برای اطلاع‌رسانی است و توصیهٔ خرید یا فروش نیست.")
    return "\n".join(parts)


@router.post("/api/tts")
async def api_tts_speak(request: Request, payload: dict) -> Response:
    _require_user(request)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="ساختار درخواست معتبر نیست")
    text = str(payload.get("text") or "")
    voice = str(payload.get("voice") or tts.DEFAULT_VOICE)
    try:
        data, cached = await tts.synthesize(text, voice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except tts.TtsUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="پخش صدا از سرور فعلاً در دسترس نیست؛ پخش مرورگر امتحان می‌شود") from exc
    return Response(
        content=data,
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-TTS-Cached": "1" if cached else "0",
        },
    )


@router.get("/api/tts/briefing-text")
def api_tts_briefing_text(request: Request) -> dict:
    user = _require_user(request)
    uid = str(user["user_id"])
    return {"ok": True, "text": build_briefing_text(uid), "voice_default": tts.DEFAULT_VOICE}
