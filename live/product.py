"""Public product layer for the personal investor assistant.

This module is intentionally separate from the research workbench. Its job is
to present a calm, useful product surface without turning historical replay
into a profit promise.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from live.config import ROOT

PROFILE_PATH = Path(os.environ.get(
    "TSE_PRODUCT_PROFILE", ROOT / "runtime_config" / "product_profile.json"))

BRAND = "همراه سرمایه"
SHORT_BRAND = "همراه"
TAGLINE = "دستیار شخصی برای نگه داشتن نظم و دیدن هزینه ها"
PUBLIC_MODE = "public-assistant"

DISCLAIMER = (
    "این محصول ابزار رصد و نظم شخصی است، نه سرویس توصیهٔ خرید یا فروش. "
    "هیچ سفارش واقعی ثبت نمی شود و نتایج گذشته تضمینی برای آینده نیست."
)

ONBOARDING = [
    {"id": "experience", "label": "تجربهٔ شما", "options": ["تازه", "متوسط", "پیشرفته"]},
    {"id": "goal", "label": "هدف اصلی", "options": ["آگاهی", "کم هزینه", "پیگیری فرصت ها"]},
    {"id": "horizon", "label": "افق زمانی", "options": ["کوتاه", "متوسط", "بلند"]},
    {"id": "risk", "label": "سطح راحتی", "options": ["محافظهکار", "متعادل", "جسور"]},
]

PLANS = [
    {"id": "demo", "name": "نسخهٔ رصد", "price": "رایگان",
     "features": ["دیدن ۲۰ نماد", "خلاصهٔ رویداد ها", "یادداشت شخصی"],
     "cta": "شروع"},
    {"id": "plus", "name": "همراه Plus", "price": "قراردادی",
     "features": ["تنظیم هدف شخصی", "گزارش هزینه ها", "پیشنمایش تغییر تنظیمات"],
     "cta": "درخواست دسترسی"},
    {"id": "team", "name": "نسخهٔ تیمی", "price": "سازمانی",
     "features": ["audit کامل", "trial registry", "اجرای ایزوله"],
     "cta": "تماس"},
]

DEFAULT_PROFILE = {
    "experience": "تازه",
    "goal": "آگاهی",
    "horizon": "متوسط",
    "risk": "محافظهکار",
    "watchlist": [],
}

_ALLOWED = {
    "experience": {"تازه", "متوسط", "پیشرفته"},
    "goal": {"آگاهی", "کم هزینه", "پیگیری فرصت ها"},
    "horizon": {"کوتاه", "متوسط", "بلند"},
    "risk": {"محافظهکار", "متعادل", "جسور"},
}


def load_profile() -> dict:
    out = dict(DEFAULT_PROFILE)
    if PROFILE_PATH.exists():
        try:
            saved = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            for k in DEFAULT_PROFILE:
                if k in saved:
                    out[k] = saved[k]
        except (json.JSONDecodeError, OSError):
            pass
    if not isinstance(out["watchlist"], list):
        out["watchlist"] = []
    return out


def merge_profile(cur: dict, patch: dict) -> tuple[dict, list[str]]:
    """Apply the valid fields of `patch` to a copy of `cur`; report the rest."""
    cur = {**DEFAULT_PROFILE, **{k: v for k, v in cur.items() if k in DEFAULT_PROFILE}}
    errors = []
    for key, value in (patch or {}).items():
        if key == "watchlist":
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                errors.append("watchlist: must be a list of symbols")
            else:
                cur[key] = value[:30]
        elif key in _ALLOWED:
            if value not in _ALLOWED[key]:
                errors.append(f"{key}: must be one of {sorted(_ALLOWED[key])}")
            else:
                cur[key] = value
        else:
            errors.append(f"{key}: unknown field")
    return cur, errors


def save_profile(patch: dict) -> tuple[dict, list[str]]:
    cur, errors = merge_profile(load_profile(), patch)
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROFILE_PATH.write_text(json.dumps(cur, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    return cur, errors


def product_info() -> dict:
    return {
        "brand": BRAND, "short_brand": SHORT_BRAND, "tagline": TAGLINE,
        "mode": PUBLIC_MODE, "disclaimer": DISCLAIMER,
        "onboarding": ONBOARDING, "plans": PLANS,
        "profile": load_profile(),
    }


def light_symbols(con) -> list[dict]:
    """Rows for the public page: quotes and news counts, no model scoring.

    The product page is for monitoring and discipline. It must not wait for
    the h3 scorer to load CatBoost and rebuild 22 features on a cold start.
    """
    from live import broker
    rows = con.execute(
        "SELECT i.symbol, i.name, q.last, q.ref, q.close, q.volume, q.state,"
        " (SELECT COUNT(*) FROM symbol_events e WHERE e.symbol = i.symbol) AS n_events,"
        " (SELECT COUNT(*) FROM news_symbols n WHERE n.symbol = i.symbol) AS n_news"
        " FROM instruments i"
        " LEFT JOIN quotes q ON q.ins_code = i.ins_code AND q.id ="
        "   (SELECT id FROM quotes WHERE ins_code = i.ins_code"
        "    ORDER BY d_even DESC, h_even DESC LIMIT 1)"
        " ORDER BY i.symbol").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        last, ref = d.get("last"), d.get("ref")
        d["change_pct"] = (last / ref - 1) if last and ref else None
        tradability, why = broker.tradability(con, d["symbol"])
        d["tradability"] = tradability
        d["halted"] = tradability != broker.TRADABILITY_ALLOWED
        d["halt_note"] = why
        out.append(d)
    return out


def brief(meta: dict, symbols: list[dict], decisions: list[dict],
          profile: dict | None = None) -> dict:
    """Build a short, human product brief from already-fetched data."""
    p = profile or load_profile()
    ranked = [s for s in symbols if s.get("score")]
    if ranked:
        ranked.sort(key=lambda s: s["score"].get("score", 0), reverse=True)
    else:
        ranked = sorted(
            [s for s in symbols if s.get("change_pct") is not None],
            key=lambda s: s["change_pct"], reverse=True)
    top = [{
        "symbol": s.get("symbol"), "name": s.get("name"),
        "rank": (s.get("score") or {}).get("rank"),
        "score": (s.get("score") or {}).get("score"),
        "change_pct": s.get("change_pct"),
        "halted": bool(s.get("halted")),
    } for s in ranked[:5]]
    watch = [s for s in symbols if s.get("symbol") in p.get("watchlist", [])]
    messages = [
        "هیچ سفارش واقعی ثبت نمی شود؛ محصول فقط رصد و نظم شخصی است.",
        "هزینهٔ رفتوبرگشت فعلی " +
        ("۲٫۶٠٪ در سناریوی تنش" if meta.get("cost_scenario") == "stress"
         else "۱٫۲۵٪ در سناریوی اصلی") + " است.",
    ]
    if meta.get("decision_mode") == "llm":
        messages.append("پیشنهاد های LLM فقط پیشنهاداند و قواعد سخت آن ها را بررسی می کند.")
    if any(d.get("llm_veto") for d in decisions):
        messages.append("برخی پیشنهاد ها توسط قواعد ایمنی رد شدهاند؛ رد شدن بخشی از کار است.")
    return {
        "market": meta.get("market"),
        "last_cycle": (meta.get("engine") or {}).get("last_cycle") or meta.get("last_cycle"),
        "symbol_count": len(symbols),
        "event_count": (meta.get("counts") or {}).get("events"),
        "decision_count": len(decisions),
        "top": top,
        "symbols": symbols,
        "watchlist": watch,
        "messages": messages,
        "profile": p,
    }
