"""Beginner-facing analytical projection of the deterministic advisor.

This module is deliberately read-only and narrow. It translates a handful of
plain choices into advisor parameters, then projects the result into a small
Persian DTO. It never writes to the database, never places an order, and never
feeds news or an LLM into the ranking.

The numbers behind the report are an unvalidated paper observation. Nothing in
this module may be read as a profit forecast or buy/sell advice.
"""

from __future__ import annotations

import sqlite3

from live import advisor
from live.config import UNIVERSE

GOAL_PRESETS = {
    "calm": {"risk": "low", "score": "easy", "limit": 3, "liquidity": "low"},
    "balanced": {"risk": "medium", "score": "normal", "limit": 5,
                 "liquidity": "medium"},
    "responsive": {"risk": "high", "score": "easy", "limit": 8,
                   "liquidity": "high"},
}
_HORIZONS = {"short": 2, "medium": 3, "long": 5}
_RISKS = {"low": "conservative", "medium": "balanced", "high": "aggressive"}
_SCORES = {"easy": 0.0, "normal": 0.15, "strict": 0.30}
_LIMITS = (3, 5, 8)
_LIQUIDITY = {"low": 0.10, "medium": 0.20, "high": 0.40}
_MIN_LIQUIDITY = (0, 5_000_000_000, 10_000_000_000, 20_000_000_000)
_COSTS = {"main", "stress"}

NOTICE = (
    "این ابزار فقط رصد و بررسی است، نه توصیهٔ خرید یا فروش. "
    "هیچ سفارش واقعی ثبت نمی شود و بررسیهای گذشته تضمینی برای آینده نیست."
)
DISCLAIMER = (
    "این صفحه فقط رصد و مشاهدهٔ کاغذی است؛ هیچ سفارش واقعی ثبت نمی شود و "
    "عملکرد گذشته تضمینی برای آینده نیست."
)
EMPTY_MESSAGE = (
    "در حال حاضر نمادی با این تنظیمات قابل بررسی نیست. "
    "سختگیری را کمتر کنید یا تنظیمات دیگری را امتحان کنید."
)
WATCHLIST_EMPTY = (
    "هیچ نماد دنبال شدهای در فهرست قابل بررسی نیست؛ "
    "فیلد دنبال کردن را پاک کنید تا فهرست کامل را ببینید."
)

_WARNINGS = {
    "stale_bars": "توجه: اطلاعات روزانه روزآمد نیست؛ فقط رصد.",
    "stale_quote": "توجه: نقل قول روزانه روزآمد نیست.",
    "halted": "توجه: نماد متوقف است؛ بررسی با احتیاط.",
    "insufficient_history": "توجه: سابقهٔ قیمتی کافی وجود ندارد.",
    "price_limit_state": "توجه: نماد در وضعیت محدودیت قیمتی است.",
    "unknown_liquidity": "توجه: نقدینگی نامشخص است.",
    "source_hole": "توجه: بخشی از اطلاعات منبع موجود نیست.",
    "conservative_risk_exclusion": (
        "توجه: حالت محافظهکارانه این نماد را کنار گذاشته است."),
    "missing_quote": "توجه: نقل قولای برای این نماد یافت نشد.",
    "below_min_liquidity": "توجه: نقدینگی آن کمتر از حد مورد نظر است.",
}
_WHATIF_NOTE = (
    "همان داده، فقط یک تنظیم تغییر کرد. ادعای سودآوری نیست؛ "
    "سختگیری امتیاز، فقط نقل قول روزانه و نمایش نماد های متوقف "
    "هم میتوانند فهرست را عوض کنند."
)


def _choice(value, allowed, name: str, default=None):
    if value is None:
        if default is None:
            raise ValueError(f"{name}: required")
        return default
    if value not in allowed:
        raise ValueError(f"{name}: invalid value")
    return value


def _parse_watchlist(watchlist) -> list[str]:
    if watchlist is None:
        return []
    if isinstance(watchlist, str):
        parts = [p.strip() for p in watchlist.replace("،", ",").split(",")]
    else:
        parts = [str(p).strip() for p in watchlist]
    seen = []
    for sym in parts:
        if sym in UNIVERSE and sym not in seen:
            seen.append(sym)
    return seen


def translate(*, goal: str = "balanced", horizon: str | None = None,
              risk: str | None = None, score: str | None = None,
              complete: bool | None = None, show_halted: bool | None = None,
              limit: int | None = None, liquidity: str | None = None,
              min_liquidity: int | None = None, cost: str | None = None,
              as_of: str | None = None) -> dict:
    """Map plain choices to a validated advisor parameter set.

    `goal` fills defaults; an explicitly supplied control always wins. `None`
    means "the caller did not touch this control".
    """
    goal = _choice(goal, GOAL_PRESETS, "goal", "balanced")
    preset = GOAL_PRESETS[goal]
    horizon = _choice(horizon, _HORIZONS, "horizon", "medium")
    risk = _choice(risk, _RISKS, "risk", preset["risk"])
    score = _choice(score, _SCORES, "score", preset["score"])
    limit = _choice(limit, _LIMITS, "limit", preset["limit"])
    liquidity = _choice(liquidity, _LIQUIDITY, "liquidity", preset["liquidity"])
    if complete is None:
        complete = True
    if show_halted is None:
        show_halted = False
    if not isinstance(complete, bool) or not isinstance(show_halted, bool):
        raise ValueError("complete/show_halted: must be boolean")
    cost = _choice(cost, _COSTS, "cost", "main")
    if min_liquidity is None:
        min_liquidity = 0
    try:
        min_liquidity = int(min_liquidity)
    except (TypeError, ValueError):
        raise ValueError("min_liquidity: invalid value")
    if min_liquidity not in _MIN_LIQUIDITY:
        raise ValueError("min_liquidity: invalid value")
    if as_of is not None and str(as_of).strip():
        as_of = str(as_of).strip().replace("-", "")
        if len(as_of) != 8 or not as_of.isdigit():
            raise ValueError("as_of: must be YYYYMMDD or null")
    else:
        as_of = None

    patch = {
        "universe_mode": "live",
        "horizon_sessions": _HORIZONS[horizon],
        "risk_tolerance": _RISKS[risk],
        "min_score": _SCORES[score],
        "max_candidates": limit,
        "weights": {"primary": 0.65, "liquidity": _LIQUIDITY[liquidity],
                    "quality": 0.15},
        "cost_scenario": cost,
        "min_liquidity": float(min_liquidity),
        "allow_halted": show_halted,
        "exclude_stale": complete,
        "as_of": as_of,
    }
    params, errors = advisor.validate_params(patch)
    if errors:
        raise ValueError("; ".join(errors))
    return {
        "params": params,
        "choices": {
            "goal": goal, "horizon": horizon, "risk": risk, "score": score,
            "complete_data_only": complete, "show_halted": show_halted,
            "max_candidates": limit, "liquidity": liquidity,
            "min_liquidity": min_liquidity, "cost": cost, "as_of": as_of,
        },
    }


def reason_for(candidate: dict) -> tuple[str, list[str]]:
    """Build only whitelisted Persian sentences from advisor evidence."""
    values = {c["name"]: c.get("value") for c in
              candidate.get("ranking_contributions", [])}
    base = float(values.get("primary_model_or_baseline") or 0.0)
    liq = float(values.get("liquidity") or 0.0)
    quality = float(values.get("data_quality") or 0.0)
    parts = []
    if base >= 0.6:
        parts.append("روند قیمتی ثبت شده")
    if liq >= 0.6:
        parts.append("نقدینگی مناسب")
    if quality == 1.0:
        parts.append("داده امروز")
    if not parts:
        parts.append("طبق تنظیمات فعلی")

    flags = set(candidate.get("risk_flags") or [])
    flags.update(candidate.get("data_quality_flags") or [])
    warnings = [_WARNINGS[f] for f in sorted(flags) if f in _WARNINGS]
    return " · ".join(parts), warnings


def _alternative(risk: str) -> str:
    return {"low": "high", "high": "low", "medium": "low"}[risk]


def build_simple(con: sqlite3.Connection, *, goal: str = "balanced",
                 horizon: str | None = None, risk: str | None = None,
                 score: str | None = None, complete: bool | None = None,
                 show_halted: bool | None = None, limit: int | None = None,
                 liquidity: str | None = None, min_liquidity: int | None = None,
                 cost: str | None = None, as_of: str | None = None,
                 watchlist=None) -> dict:
    translated = translate(goal=goal, horizon=horizon, risk=risk, score=score,
                           complete=complete, show_halted=show_halted,
                           limit=limit, liquidity=liquidity,
                           min_liquidity=min_liquidity, cost=cost, as_of=as_of)
    params, choices = translated["params"], translated["choices"]
    report = advisor.build_report(con, params)
    wanted = _parse_watchlist(watchlist)
    candidates = report["candidates"]

    shown = [c for c in candidates if not wanted or c["symbol"] in wanted]
    symbols = []
    for c in shown:
        reason, warnings = reason_for(c)
        ev = c.get("evidence") or {}
        change = ev.get("change_pct")
        value_med = ev.get("value_median_20")
        symbols.append({
            "symbol": c["symbol"],
            "reason": reason,
            "warnings": warnings,
            # Real numbers the advisor already computed; exposing them turns
            # the list from bare names into something comparable, without
            # inventing any score or forecast.
            "change_pct": round(float(change) * 100, 2) if change is not None else None,
            "value_median_20": (round(float(value_med) / 1_000_000_000)
                                if value_med is not None else None),
            "confidence": (c.get("uncertainty") or {}).get("confidence"),
            "horizon_sessions": params["horizon_sessions"],
        })

    alt_risk = _alternative(choices["risk"])
    alt_params = translate(goal=goal, horizon=horizon, risk=alt_risk,
                           score=score, complete=complete,
                           show_halted=show_halted, limit=limit,
                           liquidity=liquidity, min_liquidity=min_liquidity,
                           cost=cost, as_of=as_of)["params"]
    alt_candidates = advisor.build_report(con, alt_params)["candidates"]
    now = {c["symbol"] for c in candidates}
    other = {c["symbol"] for c in alt_candidates}
    entered = sorted(s for s in other - now if not wanted or s in wanted)
    left = sorted(s for s in now - other if not wanted or s in wanted)

    if wanted and not symbols:
        empty = WATCHLIST_EMPTY
    elif not symbols:
        empty = EMPTY_MESSAGE
    else:
        empty = ""

    return {
        "ok": True,
        "view": "review",
        "notice": NOTICE,
        "choices": choices,
        "as_of": report.get("as_of"),
        "symbols": symbols,
        "empty_message": empty,
        "what_if": {
            "setting": "risk",
            "alternative": alt_risk,
            "entered": entered,
            "left": left,
            "note": (_WHATIF_NOTE if entered or left else
                     "تغییری در فهرست ایجاد نشد. " + _WHATIF_NOTE),
        },
        "disclaimer": DISCLAIMER,
    }
