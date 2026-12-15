"""Discipline analytics, counterfactuals, coin-flip baseline, replay, and Q&A.

Every number here is computed strictly from the user's stored journal entries
and local market bars (`live/bars.py` via `live/journal.py`). Nothing fabricates
a return, places an order, or issues a buy/sell recommendation.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any, Callable

from live import journal as J


def _mean(vals: list[float]) -> float | None:
    return round(sum(vals) / len(vals), 3) if vals else None


def _is_disciplined(entry: dict) -> bool:
    tag = entry.get("discipline_tag") or "planned"
    return tag == "planned" and not bool(entry.get("condition_broken"))


def tiltmeter(entries: list[dict]) -> dict:
    """Behavioral discipline score and per-tag breakdown across journal rows."""
    done = [e for e in entries if e.get("status") == "resolved"]
    all_tagged = entries or []
    planned = sum(1 for e in all_tagged if _is_disciplined(e))
    score = round(100.0 * planned / len(all_tagged), 1) if all_tagged else None

    if len(done) < 3:
        state = "not_enough"
        label = "داده کافی نیست"
    elif score is not None and score >= 75.0:
        state = "disciplined"
        label = "منضبط"
    elif score is not None and score >= 50.0:
        state = "watchful"
        label = "نیازمند توجه"
    else:
        state = "tilted"
        label = "پرریسک رفتاری"

    by_tag: list[dict] = []
    for key, fa_label in J.DISCIPLINE_TAGS.items():
        rows = [e for e in all_tagged if (e.get("discipline_tag") or "planned") == key]
        if not rows:
            continue
        res = [e for e in rows if e.get("status") == "resolved"]
        rets = [e["return_pct"] for e in res if e.get("return_pct") is not None]
        exs = [e["excess_pct"] for e in res if e.get("excess_pct") is not None]
        by_tag.append({
            "tag": key,
            "label": fa_label,
            "count": len(rows),
            "resolved": len(res),
            "mean_return_pct": _mean(rets),
            "mean_excess_pct": _mean(exs),
            "beat_gold": sum(1 for x in exs if x > 0),
        })

    return {
        "score": score,
        "state": state,
        "label": label,
        "total": len(all_tagged),
        "resolved": len(done),
        "planned_count": planned,
        "unplanned_count": len(all_tagged) - planned,
        "by_tag": by_tag,
    }


def what_if_discipline(entries: list[dict]) -> dict:
    """Compare actual resolved results with the disciplined-only subset."""
    done = [e for e in entries if e.get("status") == "resolved"]
    actual_rets = [e["return_pct"] for e in done if e.get("return_pct") is not None]
    actual_exs = [e["excess_pct"] for e in done if e.get("excess_pct") is not None]

    clean = [e for e in done if _is_disciplined(e)]
    clean_rets = [e["return_pct"] for e in clean if e.get("return_pct") is not None]
    clean_exs = [e["excess_pct"] for e in clean if e.get("excess_pct") is not None]

    actual_ret = _mean(actual_rets)
    clean_ret = _mean(clean_rets)
    actual_ex = _mean(actual_exs)
    clean_ex = _mean(clean_exs)

    return {
        "resolved": len(done),
        "disciplined_resolved": len(clean),
        "removed_count": len(done) - len(clean),
        "actual_mean_return_pct": actual_ret,
        "disciplined_mean_return_pct": clean_ret,
        "delta_return_pct": (round(clean_ret - actual_ret, 3)
                             if clean_ret is not None and actual_ret is not None
                             else None),
        "actual_mean_excess_pct": actual_ex,
        "disciplined_mean_excess_pct": clean_ex,
        "delta_excess_pct": (round(clean_ex - actual_ex, 3)
                             if clean_ex is not None and actual_ex is not None
                             else None),
        "enough": len(done) >= 3 and len(clean) >= 1,
    }


def coin_flip_baseline(entries: list[dict], *, bars_dir: Path | str | None,
                       trials: int = 200, seed: int = 42) -> dict:
    """Random-entry baseline on the same symbols, horizons, and gold sleeve.

    Answers: did timing entries beat picking random sessions on the same names
    over the same horizon, measured against gold?
    """
    done = [e for e in entries if e.get("status") == "resolved"
            and e.get("excess_pct") is not None]
    if not done or not bars_dir:
        return {
            "ready": False,
            "resolved": len(done),
            "trials": 0,
            "actual_mean_excess_pct": _mean([e["excess_pct"] for e in done]),
            "random_mean_excess_pct": None,
            "percentile": None,
            "message": "برای مقایسه با انتخاب تصادفی، حداقل یک تصمیم حل‌شده با داده معتبر لازم است.",
        }

    bdir = Path(bars_dir)
    gold_closes, _ = J._adjusted_closes(bdir, J.GOLD_SYMBOL)
    gold_map = dict(gold_closes)
    symbol_cache: dict[str, list[tuple[str, float]]] = {}
    usable: list[tuple[dict, list[tuple[str, float]], int]] = []
    for e in done:
        sym = e["symbol"]
        if sym not in symbol_cache:
            symbol_cache[sym] = J._adjusted_closes(bdir, sym)[0]
        series = symbol_cache[sym]
        horizon = max(1, int(e.get("horizon_sessions") or 10))
        if len(series) > horizon:
            usable.append((e, series, horizon))

    if not usable:
        return {
            "ready": False,
            "resolved": len(done),
            "trials": 0,
            "actual_mean_excess_pct": _mean([e["excess_pct"] for e in done]),
            "random_mean_excess_pct": None,
            "percentile": None,
            "message": "داده تاریخی کافی برای نمادهای ژورنال جهت شبیه‌سازی تصادفی موجود نیست.",
        }

    rng = random.Random(seed)
    n_trials = max(20, min(int(trials), 500))
    trial_means: list[float] = []
    for _ in range(n_trials):
        sample_excess: list[float] = []
        for _, series, horizon in usable:
            # Pick a random valid entry index with gold benchmark on both ends
            max_idx = len(series) - horizon - 1
            for _attempt in range(8):
                idx = rng.randint(0, max_idx)
                s0, p0 = series[idx]
                s1, p1 = series[idx + horizon]
                if p0 > 0 and s0 in gold_map and s1 in gold_map and gold_map[s0] > 0:
                    ret = (p1 / p0) - 1.0
                    gret = (gold_map[s1] / gold_map[s0]) - 1.0
                    sample_excess.append((ret - gret) * 100.0)
                    break
        if sample_excess:
            trial_means.append(sum(sample_excess) / len(sample_excess))

    actual = _mean([e["excess_pct"] for e, _, _ in usable])
    if not trial_means or actual is None:
        return {
            "ready": False,
            "resolved": len(usable),
            "trials": 0,
            "actual_mean_excess_pct": actual,
            "random_mean_excess_pct": None,
            "percentile": None,
            "message": "همپوشانی کافی با طلا برای آزمون تصادفی نبود.",
        }

    rand_mean = round(sum(trial_means) / len(trial_means), 3)
    beat = sum(1 for x in trial_means if actual > x)
    pct = round(100.0 * beat / len(trial_means), 1)
    conclusive = len(usable) >= J.MIN_RESOLVED_FOR_SUMMARY
    return {
        "ready": True,
        "conclusive": conclusive,
        "resolved": len(usable),
        "trials": len(trial_means),
        "actual_mean_excess_pct": actual,
        "random_mean_excess_pct": rand_mean,
        "percentile": pct,
        "message": (
            f"عملکرد شما بالاتر از {pct}٪ سناریوهای ورود تصادفی روی همین نمادها و افق‌هاست."
            if conclusive else
            f"نمونه فعلی ({len(usable)} تصمیم) برای نتیجه‌گیری قطعی کوچک است؛ این عدد فقط برای پیگیری است."
        ),
    }


def _window_events(symbol: str, start_day: str, end_day: str) -> list[dict]:
    """Read overlapping local events/news from SQLite (best effort, read-only)."""
    try:
        from live import db as db_mod
        con = db_mod.connect()
    except Exception:
        return []
    try:
        rows = con.execute(
            "SELECT published_at, title, channel, event_type, direction "
            "FROM events "
            "WHERE (symbol = ? OR title LIKE ?) "
            "AND substr(published_at, 1, 10) BETWEEN ? AND ? "
            "ORDER BY published_at ASC LIMIT 20",
            (symbol, f"%{symbol}%", start_day, end_day)).fetchall()
        return [
            {
                "date": str(r["published_at"] or "")[:10],
                "title": str(r["title"] or "")[:160],
                "channel": r["channel"] or "",
                "event_type": r["event_type"] or "",
                "direction": r["direction"] or "",
            }
            for r in rows
        ]
    except Exception:
        return []
    finally:
        con.close()


def replay_entry(entry: dict, *, bars_dir: Path | str | None) -> dict:
    """Build a chart-ready replay window around one journal entry."""
    symbol = entry.get("symbol") or ""
    if not bars_dir:
        return {"ok": False, "error": "مسیر داده‌های قیمت در دسترس نیست"}
    closes, moves = J._adjusted_closes(Path(bars_dir), symbol)
    if not closes:
        return {"ok": False, "error": f"داده‌ای برای {symbol} یافت نشد"}

    entry_s = entry.get("entry_session")
    exit_s = entry.get("exit_session")
    decided = str(entry.get("decided_at") or "")[:10]

    sessions = [s for s, _ in closes]
    if entry_s and entry_s in sessions:
        i0 = sessions.index(entry_s)
    else:
        after = [i for i, s in enumerate(sessions) if s >= decided]
        i0 = after[0] if after else max(0, len(sessions) - 20)

    if exit_s and exit_s in sessions:
        i1 = sessions.index(exit_s)
    else:
        i1 = min(len(sessions) - 1, i0 + int(entry.get("horizon_sessions") or 10))

    lo = max(0, i0 - 15)
    hi = min(len(closes), i1 + 10)
    window_bars = [{"session": s, "close": round(c, 4)} for s, c in closes[lo:hi]]
    start_day = window_bars[0]["session"]
    end_day = window_bars[-1]["session"]

    return {
        "ok": True,
        "entry": {
            "id": entry.get("id"),
            "symbol": symbol,
            "action": entry.get("action"),
            "discipline_tag": entry.get("discipline_tag") or "planned",
            "discipline_label": J.DISCIPLINE_TAGS.get(
                entry.get("discipline_tag") or "planned", "طبق برنامه"),
            "reason": entry.get("reason"),
            "decided_at": entry.get("decided_at"),
            "entry_session": entry_s,
            "entry_price": entry.get("entry_price"),
            "exit_session": exit_s,
            "exit_price": entry.get("exit_price"),
            "exit_condition": entry.get("exit_condition"),
            "return_pct": entry.get("return_pct"),
            "excess_pct": entry.get("excess_pct"),
            "mae_pct": entry.get("mae_pct"),
            "mfe_pct": entry.get("mfe_pct"),
            "condition_broken": entry.get("condition_broken"),
            "status": entry.get("status"),
        },
        "bars": window_bars,
        "capital_actions": [
            m.as_dict() for m in moves if start_day <= m.session <= end_day
        ],
        "events": _window_events(symbol, start_day, end_day),
    }


def analytics_bundle(data: dict, *, bars_dir: Path | str | None) -> dict:
    """Combined Tiltmeter + What-If + MAE/MFE + Coin-Flip response."""
    entries = list(data.get("entries") or [])
    done = [e for e in entries if e.get("status") == "resolved"]
    maes = [e["mae_pct"] for e in done if e.get("mae_pct") is not None]
    mfes = [e["mfe_pct"] for e in done if e.get("mfe_pct") is not None]
    return {
        "ok": True,
        "tiltmeter": tiltmeter(entries),
        "what_if": what_if_discipline(entries),
        "coin_flip": coin_flip_baseline(entries, bars_dir=bars_dir),
        "excursion": {
            "resolved": len(done),
            "mean_mae_pct": _mean(maes),
            "mean_mfe_pct": _mean(mfes),
            "worst_mae_pct": min(maes) if maes else None,
            "best_mfe_pct": max(mfes) if mfes else None,
        },
        "notice": "تحلیل رفتاری و بازدهی فقط از روی تصمیم‌های ثبت‌شده خودت محاسبه می‌شود و توصیهٔ خرید یا فروش نیست.",
    }


def _deterministic_qa(question: str, entries: list[dict]) -> str:
    if not entries:
        return "هنوز هیچ تصمیمی در ژورنال ثبت نشده است تا بتوانم دربارهٔ آن پاسخ دهم."
    done = [e for e in entries if e.get("status") == "resolved"]
    tilt = tiltmeter(entries)
    wi = what_if_discipline(entries)

    if not done:
        return (
            f"تا الان {len(entries)} تصمیم ثبت شده که همه هنوز «باز» هستند و افق آن‌ها کامل نشده است. "
            f"امتیاز انضباط ثبت‌شده: {tilt['score']}٪ ({tilt['label']})."
        )

    by_sym: dict[str, list[float]] = {}
    for e in done:
        if e.get("excess_pct") is not None:
            by_sym.setdefault(e["symbol"], []).append(e["excess_pct"])
    sym_summary = ", ".join(
        f"{s}: میانگین نسبت به طلا {_mean(v)}٪ ({len(v)} بار)"
        for s, v in sorted(by_sym.items(), key=lambda kv: _mean(kv[1]) or 0.0, reverse=True)[:5]
    )
    maes = [e["mae_pct"] for e in done if e.get("mae_pct") is not None]
    mfes = [e["mfe_pct"] for e in done if e.get("mfe_pct") is not None]
    parts = [
        f"از {len(entries)} تصمیم ثبت‌شده، {len(done)} مورد حل شده است.",
        f"وضعیت انضباط: {tilt['label']} ({tilt['score']}٪ مطابق برنامه؛ {tilt['unplanned_count']} مورد هیجانی/نقض شرط).",
    ]
    if wi["delta_excess_pct"] is not None:
        parts.append(
            f"در شبیه‌ساز What-If، حذف تصمیم‌های بی‌انضباط میانگین اختلاف با طلا را از "
            f"{wi['actual_mean_excess_pct']}٪ به {wi['disciplined_mean_excess_pct']}٪ تغییر می‌دهد "
            f"(تفاوت: {wi['delta_excess_pct']:+}٪)."
        )
    if maes and mfes:
        parts.append(f"میانگین بدترین افت میانهٔ راه (MAE) برابر { _mean(maes) }٪ و بیشترین رشد میانهٔ راه (MFE) برابر { _mean(mfes) }٪ بوده است.")
    if sym_summary:
        parts.append(f"عملکرد به تفکیک نماد: {sym_summary}.")
    return "\n".join(parts)


def journal_qa(question: str, data: dict, *,
               client: Callable[[str, dict], dict] | None = None,
               use_llm: bool = True) -> dict:
    """Answer a Persian question about the user's own journal history."""
    q = str(question or "").strip()
    if not q:
        raise J.JournalError("سؤال را بنویس")
    if len(q) > 500:
        raise J.JournalError("متن سؤال حداکثر ۵۰۰ نویسه است")

    entries = list(data.get("entries") or [])
    fallback = _deterministic_qa(q, entries)
    if not entries:
        return {"ok": True, "answer": fallback, "engine": "deterministic"}

    if use_llm:
        c = client
        if c is None:
            try:
                from live import events as E
                if E.ollama_available():
                    from live.news_impact import _ollama_client
                    c = lambda p, s: _ollama_client(p, s, num_predict=600)
            except Exception:
                c = None
        if c is not None:
            tilt = tiltmeter(entries)
            wi = what_if_discipline(entries)
            compact = [
                {
                    "date": str(e.get("decided_at") or "")[:10],
                    "symbol": e.get("symbol"),
                    "action": e.get("action"),
                    "tag": e.get("discipline_tag") or "planned",
                    "return_pct": e.get("return_pct"),
                    "excess_pct": e.get("excess_pct"),
                    "mae_pct": e.get("mae_pct"),
                    "mfe_pct": e.get("mfe_pct"),
                    "condition_broken": e.get("condition_broken"),
                    "status": e.get("status"),
                }
                for e in entries[-40:]
            ]
            prompt = (
                "تو تحلیلگر بی‌طرف ژورنال تصمیم شخصی کاربر هستی. فقط بر اساس داده‌های واقعی زیر به فارسی پاسخ بده. "
                "هیچ عدد جدیدی نساز و هیچ توصیهٔ خرید یا فروش نده.\n"
                f"خلاصه انضباط: {tilt}\n"
                f"What-If: {wi}\n"
                f"ردیف‌های ژورنال: {compact}\n"
                f"سؤال کاربر: {q}\n"
                "فقط JSON با کلید answer برگردان."
            )
            schema = {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            }
            try:
                out = c(prompt, schema) or {}
                ans = str(out.get("answer") or "").strip()
                if ans:
                    return {"ok": True, "answer": ans, "engine": "llm"}
            except Exception:
                pass

    return {"ok": True, "answer": fallback, "engine": "deterministic"}
