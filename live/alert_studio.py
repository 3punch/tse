"""Natural-language alert studio: Persian text -> validated rule -> panel notice.

The LLM never executes code. It only translates a sentence into a small JSON
rule from an allowlist. A deterministic evaluator then checks stored market
snapshots, and the only delivery channel is the user's own panel.

Rule shape
----------
{"when": {"all": [
    {"type": "price", "symbol": "فولاد", "op": ">=", "value": 5000},
    {"type": "indicator", "symbol": "فولاد", "name": "rsi14", "op": "<=", "value": 30}
]}, "cooldown_h": 12}

No arbitrary expressions, no Python, no order path.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from live.config import ROOT

ALERT_STUDIO_PATH = Path(os.environ.get(
    "TSE_ALERT_STUDIO_PATH", ROOT / "runtime_config" / "alert_studio.json"))

OPS = {">": "بزرگتر از", ">=": "بزرگتر یا مساوی",
       "<": "کمتر از", "<=": "کمتر یا مساوی"}
OP_ALIASES = {">=": ">=", "=>": ">=", "≥": ">=", "<=": "<=", "=<": "<=", "≤": "<=",
              ">": ">", "<": "<"}

INDICATORS = {
    "rsi14": {"label": "RSI ۱۴", "field": "rsi14", "scale": 1.0, "unit": "index"},
    "adx14": {"label": "ADX ۱۴", "field": "adx14", "scale": 1.0, "unit": "index"},
    "dist_sma20": {"label": "فاصله از میانگین ۲۰ روزه",
                   "field": "dist_sma20", "scale": 100.0, "unit": "percent"},
    "dist_sma50": {"label": "فاصله از میانگین ۵۰ روزه",
                   "field": "dist_sma50", "scale": 100.0, "unit": "percent"},
    "drawdown": {"label": "افت از سقف", "field": "drawdown",
                 "scale": -100.0, "unit": "percent"},
    "volume_ratio20": {"label": "حجم نسبت به میانگین ۲۰ روزه",
                       "field": "volume_ratio20", "scale": 1.0, "unit": "ratio"},
    "atr_pct": {"label": "ATR درصدی", "field": "atr_pct",
                "scale": 100.0, "unit": "percent"},
    "bb_width_ratio": {"label": "پهنای باند بولینگر نسبت به میانه",
                       "field": "bb_width_ratio", "scale": 1.0, "unit": "ratio"},
    "flat_share20": {"label": "سهم کندلهای بی‌معامله",
                     "field": "flat_share20", "scale": 100.0, "unit": "percent"},
}

PATTERNS = {
    "near_high_20": {"label": "نزدیک سقف ۲۰ روزه", "field": "range_pos20",
                     "op": ">=", "value": 0.98},
    "near_low_20": {"label": "نزدیک کف ۲۰ روزه", "field": "range_pos20",
                    "op": "<=", "value": 0.02},
}

CHANGE_PERIODS = {"1d": "یک روزه", "5d": "۵ روزه", "20d": "۲۰ روزه"}
CHANGE_FIELDS = {"1d": "ret", "5d": "ret_5", "20d": "ret_20"}
MAX_CONDITIONS = 8
MAX_RULES = 200
MAX_NOTIFICATIONS = 300


class AlertStudioError(ValueError):
    """Rejected rule or input, with a Persian message for the user."""


# --------------------------------------------------------------------------
# Storage — atomic and corrupt-tolerant like the journal/notes files
# --------------------------------------------------------------------------
def load(path: Path | str | None = None) -> dict:
    p = Path(path) if path else ALERT_STUDIO_PATH
    empty = {"version": 1, "rules": [], "notifications": [],
             "degraded": False, "path": str(p)}
    if not p.exists():
        return empty
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**empty, "degraded": True}
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        return {**empty, "degraded": True}
    if not isinstance(data.get("notifications"), list):
        data["notifications"] = []
    data.setdefault("version", 1)
    data["degraded"] = False
    data["path"] = str(p)
    return data


def _atomic_write(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in data.items() if k not in ("degraded", "path")}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".json.tmp")
    os.close(fd)
    try:
        Path(tmp).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(data: dict, path: Path | str | None = None) -> dict:
    p = Path(path) if path else ALERT_STUDIO_PATH
    _atomic_write(data, p)
    return {"ok": True, "rules": len(data.get("rules") or []),
            "notifications": len(data.get("notifications") or [])}


# --------------------------------------------------------------------------
# Rule validation and Persian description
# --------------------------------------------------------------------------
def _finite(value: Any, field: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise AlertStudioError(f"{field} باید عدد باشد") from None
    if not math.isfinite(v):
        raise AlertStudioError(f"{field} باید عدد معتبر باشد")
    return v


def _op(raw: Any) -> str:
    op = OP_ALIASES.get(str(raw or ">=").strip())
    if not op:
        raise AlertStudioError("عملگر مقایسه پشتیبانی نمی‌شود")
    return op


def validate_condition(raw: dict, universe: Iterable[str]) -> dict:
    if not isinstance(raw, dict):
        raise AlertStudioError("شرط باید یک شیء باشد")
    ctype = str(raw.get("type") or "").strip()
    uni = set(universe)
    if ctype == "calendar":
        day = str(raw.get("date") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            raise AlertStudioError("تاریخ باید به شکل ۱۴۰۵-۰۹-۲۴ باشد")
        return {"type": "calendar", "date": day}
    symbol = str(raw.get("symbol") or "").strip()
    if not symbol:
        raise AlertStudioError("نماد هر شرط لازم است")
    if uni and symbol not in uni:
        raise AlertStudioError(f"نماد «{symbol}» در فهرست پوشش نیست")
    if ctype == "price":
        value = _finite(raw.get("value"), "قیمت")
        if value <= 0:
            raise AlertStudioError("قیمت باید مثبت باشد")
        return {"type": "price", "symbol": symbol, "op": _op(raw.get("op")),
                "value": value}
    if ctype == "change_pct":
        period = str(raw.get("period") or "1d").strip()
        if period not in CHANGE_PERIODS:
            raise AlertStudioError("دورهٔ تغییر باید 1d، 5d یا 20d باشد")
        return {"type": "change_pct", "symbol": symbol, "period": period,
                "op": _op(raw.get("op")),
                "value": _finite(raw.get("value"), "درصد تغییر")}
    if ctype == "indicator":
        name = str(raw.get("name") or "").strip()
        if name not in INDICATORS:
            raise AlertStudioError("اندیکاتور پشتیبانی نمی‌شود")
        value = _finite(raw.get("value"), "مقدار اندیکاتور")
        if name == "rsi14" and not 0 <= value <= 100:
            raise AlertStudioError("RSI باید بین ۰ و ۱۰۰ باشد")
        return {"type": "indicator", "symbol": symbol, "name": name,
                "op": _op(raw.get("op")), "value": value}
    if ctype == "pattern":
        name = str(raw.get("name") or "").strip()
        if name not in PATTERNS:
            raise AlertStudioError("الگوی نمودار پشتیبانی نمی‌شود")
        p = PATTERNS[name]
        value = raw.get("value", p["value"])
        value = _finite(value, "آستانهٔ الگو")
        if not 0 <= value <= 1:
            raise AlertStudioError("آستانهٔ الگو باید بین ۰ و ۱ باشد")
        return {"type": "pattern", "symbol": symbol, "name": name,
                "op": _op(raw.get("op") or p["op"]), "value": value}
    if ctype == "codal_recent":
        days = int(_finite(raw.get("days", 7), "تعداد روز کدال"))
        if not 1 <= days <= 30:
            raise AlertStudioError("بازهٔ کدال باید بین ۱ تا ۳۰ روز باشد")
        return {"type": "codal_recent", "symbol": symbol, "days": days}
    if ctype == "journal_broken":
        return {"type": "journal_broken", "symbol": symbol}
    raise AlertStudioError("نوع شرط پشتیبانی نمی‌شود")


def _extract_when(when: Any) -> tuple[str, list[Any] | None]:
    if isinstance(when, dict):
        if "any" in when and isinstance(when.get("any"), list):
            return "any", when.get("any")
        return "all", when.get("all")
    return "all", when if isinstance(when, list) else None


def rule_conditions(rule: dict) -> tuple[str, list[dict]]:
    mode, conds = _extract_when(rule.get("when"))
    return mode, list(conds or [])


def validate_rule(raw: dict, universe: Iterable[str], *,
                  user_id: str = "local") -> dict:
    if not isinstance(raw, dict):
        raise AlertStudioError("قاعده باید یک شیء باشد")
    mode, conds = _extract_when(raw.get("when"))
    if not isinstance(conds, list) or not conds:
        raise AlertStudioError("قاعده باید حداقل یک شرط داشته باشد")
    if len(conds) > MAX_CONDITIONS:
        raise AlertStudioError(f"حداکثر {MAX_CONDITIONS} شرط در یک قاعده مجاز است")
    clean = [validate_condition(c, universe) for c in conds]
    cooldown = raw.get("cooldown_h", 12)
    try:
        cooldown = float(cooldown)
    except (TypeError, ValueError):
        cooldown = 12.0
    if not 0 < cooldown <= 24 * 30:
        cooldown = 12.0
    now = datetime.now().isoformat(timespec="seconds")
    rule = {
        "id": str(raw.get("id") or uuid.uuid4().hex[:12]),
        "user_id": str(raw.get("user_id") or user_id),
        "name": str(raw.get("name") or "هشدار هوشمند").strip()[:120],
        "text": str(raw.get("text") or "").strip()[:1000],
        "enabled": bool(raw.get("enabled", True)),
        "when": {mode: clean},
        "cooldown_h": cooldown,
        "created_at": str(raw.get("created_at") or now),
        "updated_at": now,
        "last_fired_at": raw.get("last_fired_at"),
    }
    return rule


def _n(value: float) -> str:
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def describe_condition(cond: dict) -> str:
    ctype = cond.get("type")
    if ctype == "calendar":
        return f"تاریخ شمسی برابر {cond['date']} باشد"
    sym = cond.get("symbol", "")
    if ctype == "price":
        return f"قیمت {sym} {OPS[cond['op']]} {_n(cond['value'])} باشد"
    if ctype == "change_pct":
        return (f"تغییر {CHANGE_PERIODS[cond['period']]} {sym} "
                f"{OPS[cond['op']]} {_n(cond['value'])}٪ باشد")
    if ctype == "indicator":
        return (f"{INDICATORS[cond['name']]['label']} {sym} "
                f"{OPS[cond['op']]} {_n(cond['value'])} باشد")
    if ctype == "pattern":
        return (f"{PATTERNS[cond['name']]['label']} برای {sym} "
                f"برقرار باشد ({OPS[cond['op']]} {_n(cond['value'])})")
    if ctype == "codal_recent":
        return f"اطلاعیه کدال جدید برای {sym} در {cond['days']} روز اخیر آمده باشد"
    if ctype == "journal_broken":
        return f"شرط خروج ژورنال برای {sym} نقض شده باشد"
    return str(cond)


def describe_rule(rule: dict) -> str:
    mode, conds = rule_conditions(rule)
    joiner = " یا " if mode == "any" else " و "
    return joiner.join(describe_condition(c) for c in conds)


def summarize_rule(rule: dict) -> str:
    return (f"اگر {describe_rule(rule)}، در پنل تو اطلاع‌رسانی می‌شود "
            f"(حداقل {_n(float(rule.get('cooldown_h', 12)))} ساعت بین دو اطلاع).")


# --------------------------------------------------------------------------
# Persian text -> structured rule
# --------------------------------------------------------------------------
_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_text(text: str) -> str:
    s = str(text or "").translate(_FA_DIGITS)
    s = s.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    s = s.replace("\u066c", "").replace("\u066b", ".")
    return re.sub(r"\s+", " ", s).strip()


def _number(token: str, tail: str = "") -> float | None:
    try:
        v = float(token.replace(",", ""))
    except (TypeError, ValueError):
        return None
    tail = tail.strip()
    if tail.startswith("میلیارد"):
        v *= 1_000_000_000
    elif tail.startswith("میلیون"):
        v *= 1_000_000
    elif tail.startswith("هزار"):
        v *= 1_000
    return v


def _find_symbol(text: str, universe: Iterable[str]) -> str | None:
    for sym in sorted(set(universe), key=len, reverse=True):
        if sym and sym in text:
            return sym
    return None


def _today_jalali_default() -> str:
    try:
        import jdatetime
        return jdatetime.date.fromgregorian(date=date.today()).strftime("%Y-%m-%d")
    except Exception:
        return date.today().isoformat()


def _parse_clause(clause: str, fallback_symbol: str | None,
                  universe: Iterable[str], today_jalali: str) -> list[dict]:
    """Extract all recognized conditions inside one clause."""
    s = clause
    symbol = _find_symbol(s, universe) or fallback_symbol
    conds: list[dict] = []
    # Mask matched spans so later checks (especially price) never grab an
    # RSI threshold, day count, or percentage number by mistake.
    rest = s

    # calendar date: 1405-09-24 or 1405/09/24
    m = re.search(r"(1[34]\d{2})[\/\-](\d{1,2})[\/\-](\d{1,2})", rest)
    if m:
        conds.append({"type": "calendar",
                      "date": f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"})
        rest = rest[:m.start()] + " " + rest[m.end():]
    elif "امروز" in rest and ("تاریخ" in rest or "روز" in rest):
        conds.append({"type": "calendar", "date": today_jalali})

    # Codal recent notice
    if symbol and "کدال" in rest:
        dm = re.search(r"(\d+)\s*روز", rest)
        days = int(dm.group(1)) if dm else 7
        days = max(1, min(days, 30))
        conds.append({"type": "codal_recent", "symbol": symbol, "days": days})
        if dm:
            rest = rest[:dm.start()] + " " + rest[dm.end():]

    # Journal exit condition broken
    if symbol and "شرط خروج" in rest:
        conds.append({"type": "journal_broken", "symbol": symbol})

    # RSI
    if symbol and re.search(r"\brsi\b|آر\s*اس\s*آی", rest, re.I):
        m = re.search(r"(?:rsi|آر\s*اس\s*آی)[^\d]{0,20}(\d+(?:[.,]\d+)?)", rest, re.I)
        if m:
            val = _number(m.group(1))
            window = rest[max(0, m.start() - 10):m.end() + 20]
            below = bool(re.search(r"زیر|کمتر|پایین|<=|≤", window))
            op = "<=" if below else ">="
            if val is not None:
                conds.append({"type": "indicator", "symbol": symbol,
                              "name": "rsi14", "op": op, "value": val})
                rest = rest[:m.start()] + " " + rest[m.end():]

    # drawdown from high
    if symbol and "افت" in rest and ("سقف" in rest or "بالاترین" in rest):
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:درصد|٪|%)", rest)
        if m:
            val = _number(m.group(1))
            if val is not None:
                conds.append({"type": "indicator", "symbol": symbol,
                              "name": "drawdown", "op": ">=", "value": val})
                rest = rest[:m.start()] + " " + rest[m.end():]

    # volume ratio
    if symbol and "حجم" in rest and "برابر" in rest:
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*برابر", rest)
        if m:
            val = _number(m.group(1))
            if val is not None:
                conds.append({"type": "indicator", "symbol": symbol,
                              "name": "volume_ratio20", "op": ">=", "value": val})
                rest = rest[:m.start()] + " " + rest[m.end():]

    # percent change
    if symbol and re.search(r"درصد|٪|%", rest):
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:درصد|٪|%)", rest)
        if m:
            val = _number(m.group(1))
            if val is not None:
                period = "1d"
                pm = re.search(r"(5|20)\s*روز|(پنج|بیست)\s*روز", rest)
                if pm:
                    period = "5d" if (pm.group(1) == "5" or pm.group(2) == "پنج") else "20d"
                    rest = rest[:pm.start()] + " " + rest[pm.end():]
                if re.search(r"افت|کاهش|پایین|منفی", rest):
                    conds.append({"type": "change_pct", "symbol": symbol,
                                  "period": period, "op": "<=", "value": -abs(val)})
                    rest = rest[:m.start()] + " " + rest[m.end():]
                elif re.search(r"رشد|افزایش|بالا|مثبت", rest):
                    conds.append({"type": "change_pct", "symbol": symbol,
                                  "period": period, "op": ">=", "value": abs(val)})
                    rest = rest[:m.start()] + " " + rest[m.end():]

    # chart pattern (20-day high/low)
    if symbol and ("شکست" in rest or "نزدیک سقف" in rest or "نزدیک کف" in rest
                   or (("سقف" in rest or "کف" in rest) and "۲۰ روز" in rest)
                   or (("سقف" in rest or "کف" in rest) and "20 روز" in rest)):
        if "سقف" in rest or "بالا" in rest:
            conds.append({"type": "pattern", "symbol": symbol,
                          "name": "near_high_20", "op": ">=", "value": 0.98})
        elif "کف" in rest or "پایین" in rest:
            conds.append({"type": "pattern", "symbol": symbol,
                          "name": "near_low_20", "op": "<=", "value": 0.02})

    # price threshold — avoid day counts like "5 روز"
    if symbol and ("قیمت" in rest or "سهم" in rest or "رسید" in rest
                   or "تومان" in rest or "ریال" in rest or not conds):
        cleaned = re.sub(r"\d+\s*روز(?:ه)?", " ", rest)
        m = re.search(
            r"(?:قیمت(?:\s+سهم)?|سهم|بالای|زیر|بیشتر از|کمتر از|رسید(?: به)?|>=|<=|>|<)"
            r"[^\d]{0,20}(\d[\d,\.]*)\s*(هزار|میلیون|میلیارد)?",
            cleaned)
        if not m and ("قیمت" in cleaned or "سهم" in cleaned or "رسید" in cleaned):
            m = re.search(r"(\d[\d,\.]*)\s*(هزار|میلیون|میلیارد)?", cleaned)
        if m:
            val = _number(m.group(1), m.group(2) or "")
            if val is not None and val > 0:
                window = cleaned[max(0, m.start() - 12):m.end() + 12]
                below = bool(re.search(r"زیر|کمتر|پایین|<=|≤", window))
                op = "<=" if below else ">="
                conds.append({"type": "price", "symbol": symbol,
                              "op": op, "value": val})
    return conds


def fallback_parse(text: str, universe: Iterable[str], *,
                   today_jalali: str | None = None) -> dict:
    """Deterministic parser for common Persian phrasings.

    This is the safety net when Ollama is down. It deliberately returns a
    clarification instead of guessing when the condition is not recognizable.
    """
    s = normalize_text(text)
    if not s:
        return {"status": "needs_clarification",
                "question": "متن هشدار را بنویس؛ مثلاً «اگر قیمت فولاد بالای ۵۰۰۰ رفت خبرم کن»."}
    today = today_jalali or _today_jalali_default()
    symbol = _find_symbol(s, universe)
    # Split on explicit connectors (" یا " / " و ") when parsing multi-condition rules
    parts = [p.strip() for p in re.split(r"\s+(?:یا|و)\s+", s) if p.strip()]
    use_or = bool(re.search(r"\s+یا\s+", s))
    conds: list[dict] = []
    if len(parts) > 1:
        for part in parts:
            conds.extend(_parse_clause(part, symbol, universe, today))
    if not conds:
        conds = _parse_clause(s, symbol, universe, today)
        use_or = False

    if not conds:
        if not symbol:
            return {"status": "needs_clarification",
                    "question": "نماد را مشخص کن (مثلاً فولاد) و بگو چه شرطی باید برقرار شود."}
        return {"status": "needs_clarification",
                "question": f"برای {symbol} شرط را دقیق‌تر بنویس؛ مثلاً «قیمت بالای ۵۰۰۰» یا «RSI زیر ۳۰»."}
    mode = "any" if (use_or and len(conds) > 1) else "all"
    rule = {"name": f"هشدار {symbol or 'تقویمی'}",
            "text": str(text), "when": {mode: conds}}
    try:
        clean = validate_rule(rule, universe)
    except AlertStudioError as exc:
        return {"status": "needs_clarification", "question": str(exc)}
    return {"status": "ok", "rule": clean, "summary": summarize_rule(clean),
            "engine": "fallback"}


def _llm_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": ["ok", "needs_clarification"]},
            "question": {"type": "string"},
            "summary": {"type": "string"},
            "rule": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "cooldown_h": {"type": "number"},
                    "when": {"type": "object", "properties": {
                        "all": {"type": "array", "items": {"type": "object"}},
                        "any": {"type": "array", "items": {"type": "object"}},
                    }},
                },
            },
        },
        "required": ["status"],
    }


def _llm_prompt(text: str, universe: Iterable[str], today_jalali: str) -> str:
    return (
        "تو مترجم هشدار فارسی به JSON هستی. هیچ کدی اجرا نکن و فقط JSON بده.\n"
        f"امروز شمسی: {today_jalali}\n"
        "نمادهای مجاز: " + "، ".join(universe) + "\n"
        "انواع شرط مجاز:\n"
        "- price: {type:'price',symbol,op:'>'|'>='|'<'|'<=',value}\n"
        "- change_pct: {type:'change_pct',symbol,period:'1d'|'5d'|'20d',op,value}\n"
        "- indicator: {type:'indicator',symbol,name:'rsi14'|'adx14'|'dist_sma20'|'dist_sma50'|'drawdown'|'volume_ratio20'|'atr_pct'|'bb_width_ratio'|'flat_share20',op,value}\n"
        "- pattern: {type:'pattern',symbol,name:'near_high_20'|'near_low_20',op,value}\n"
        "- calendar: {type:'calendar',date:'YYYY-MM-DD'}\n"
        "- codal_recent: {type:'codal_recent',symbol,days}\n"
        "- journal_broken: {type:'journal_broken',symbol}\n"
        "قاعده: {name, cooldown_h, when:{all:[...]}} یا برای شرط‌های «یا» از {any:[...]} استفاده کن.\n"
        "اگر نماد یا شرط یا واحد مبهم است، status را needs_clarification بگذار و "
        "سؤال کوتاه فارسی بپرس. اگر ممکن است چند شرط را با all ترکیب کن. "
        "فقط JSON برگردان.\n\nمتن کاربر:\n" + text
    )


def _default_llm_client(prompt: str, schema: dict) -> dict:
    from live.news_impact import _ollama_client
    return _ollama_client(prompt, schema, num_predict=1200)


def compile_text(text: str, universe: Iterable[str], *,
                 today_jalali: str | None = None,
                 client: Callable[[str, dict], dict] | None = None,
                 use_llm: bool = True) -> dict:
    """Translate Persian text to a validated rule.

    LLM is optional: without it, fallback_parse handles common price/RSI/percent
    and calendar phrasings. The LLM result is still validated by the same
    allowlist before it can be saved.
    """
    raw_text = str(text or "").strip()
    if not raw_text:
        return {"status": "needs_clarification",
                "question": "متن هشدار را بنویس.", "engine": "none"}
    if len(raw_text) > 1000:
        raise AlertStudioError("متن هشدار حداکثر ۱۰۰۰ نویسه است")
    today = today_jalali or _today_jalali_default()
    uni = list(universe)
    llm_error = ""
    if use_llm:
        c = client
        if c is None:
            try:
                from live import events as E
                if E.ollama_available():
                    c = _default_llm_client
            except Exception as exc:  # noqa: BLE001
                llm_error = str(exc)
        if c is not None:
            try:
                out = c(_llm_prompt(raw_text, uni, today), _llm_schema()) or {}
                if isinstance(out, dict) and out.get("status") == "needs_clarification":
                    # The model sometimes asks for clarification on a sentence
                    # the deterministic parser already understands. Prefer the
                    # confident parse over an unnecessary question.
                    fb = fallback_parse(raw_text, uni, today_jalali=today)
                    if fb.get("status") == "ok":
                        fb["engine"] = "fallback_after_llm_clarify"
                        return fb
                    return {"status": "needs_clarification",
                            "question": str(out.get("question") or
                                            "لطفاً شرط هشدار را دقیق‌تر بنویس."),
                            "engine": "llm"}
                if isinstance(out, dict) and out.get("status") == "ok" and out.get("rule"):
                    rule_raw = dict(out["rule"])
                    rule_raw.setdefault("text", raw_text)
                    clean = validate_rule(rule_raw, uni)
                    return {"status": "ok", "rule": clean,
                            "summary": summarize_rule(clean),
                            "engine": "llm"}
                llm_error = "invalid LLM response"
            except Exception as exc:  # noqa: BLE001
                llm_error = f"{type(exc).__name__}: {exc}"
    out = fallback_parse(raw_text, uni, today_jalali=today)
    if llm_error and out.get("status") == "ok":
        out["engine"] = "fallback_after_llm_error"
    return out


# --------------------------------------------------------------------------
# Evaluation — deterministic over screener snapshots
# --------------------------------------------------------------------------
def _snap_value(cond: dict, snap: dict) -> float | None:
    ctype = cond.get("type")
    if ctype == "price":
        v = snap.get("close")
        return None if v is None else float(v)
    if ctype == "change_pct":
        v = snap.get(CHANGE_FIELDS[cond["period"]])
        return None if v is None else float(v) * 100.0
    if ctype == "indicator":
        info = INDICATORS[cond["name"]]
        v = snap.get(info["field"])
        return None if v is None else float(v) * float(info["scale"])
    if ctype == "pattern":
        v = snap.get(PATTERNS[cond["name"]]["field"])
        return None if v is None else float(v)
    return None


def _cmp(value: float, op: str, target: float) -> bool:
    if op == ">":
        return value > target
    if op == ">=":
        return value >= target
    if op == "<":
        return value < target
    if op == "<=":
        return value <= target
    return False


def _eval_one(cond: dict, snapshots: dict[str, dict], *,
              today_jalali: str) -> tuple[bool, dict | None]:
    ctype = cond.get("type")
    if ctype == "calendar":
        if str(cond.get("date")) != str(today_jalali):
            return False, None
        return True, {"type": "calendar", "date": today_jalali}
    sym = cond.get("symbol")
    snap = snapshots.get(sym)
    if not snap:
        return False, None
    if ctype == "codal_recent":
        age = snap.get("codal_recent_days")
        if age is None or float(age) > float(cond.get("days", 7)):
            return False, None
        return True, {"type": "codal_recent", "symbol": sym,
                      "age_days": age, "target_days": cond.get("days", 7)}
    if ctype == "journal_broken":
        if not snap.get("journal_broken"):
            return False, None
        return True, {"type": "journal_broken", "symbol": sym, "broken": True}
    value = _snap_value(cond, snap)
    if value is None:
        return False, None
    if not _cmp(value, cond.get("op", ">="), float(cond.get("value", 0))):
        return False, None
    return True, {"type": ctype, "symbol": sym,
                  "value": round(value, 4), "op": cond["op"],
                  "target": cond["value"]}


def evaluate_rule(rule: dict, snapshots: dict[str, dict], *,
                  today_jalali: str) -> tuple[bool, list[dict]]:
    mode, conds = rule_conditions(rule)
    observed: list[dict] = []
    if not conds:
        return False, observed
    if mode == "any":
        matched = False
        for cond in conds:
            ok, obs = _eval_one(cond, snapshots, today_jalali=today_jalali)
            if ok:
                matched = True
                if obs:
                    observed.append(obs)
        return matched, observed
    for cond in conds:
        ok, obs = _eval_one(cond, snapshots, today_jalali=today_jalali)
        if not ok:
            return False, observed
        if obs:
            observed.append(obs)
    return True, observed


def _cooldown_ok(rule: dict, now: datetime) -> bool:
    last = rule.get("last_fired_at")
    if not last:
        return True
    try:
        prev = datetime.fromisoformat(str(last))
    except ValueError:
        return True
    if prev.tzinfo is not None and now.tzinfo is None:
        now = now.replace(tzinfo=prev.tzinfo)
    return now - prev >= timedelta(hours=float(rule.get("cooldown_h", 12)))


def evaluate_rules(data: dict, snapshots: dict[str, dict], *,
                   user_id: str, today_jalali: str,
                   now: datetime | None = None,
                   persist: bool = True) -> tuple[dict, list[dict]]:
    now = now or datetime.now()
    fired: list[dict] = []
    rules = list(data.get("rules") or [])
    for rule in rules:
        if rule.get("user_id") != user_id or not rule.get("enabled", True):
            continue
        ok, observed = evaluate_rule(rule, snapshots, today_jalali=today_jalali)
        if not ok or not _cooldown_ok(rule, now):
            continue
        stamp = now.isoformat(timespec="seconds")
        _, conds = rule_conditions(rule)
        note = {
            "id": uuid.uuid4().hex[:12],
            "user_id": user_id,
            "rule_id": rule["id"],
            "rule_name": rule.get("name") or "هشدار هوشمند",
            "symbol": next((c.get("symbol") for c in conds
                            if c.get("symbol")), None),
            "title": f"هشدار: {rule.get('name') or 'شرط تو'}",
            "body": summarize_rule(rule),
            "observed": observed,
            "created_at": stamp,
            "read": False,
        }
        fired.append(note)
        rule["last_fired_at"] = stamp
        rule["updated_at"] = stamp
    if persist and fired:
        notes = list(data.get("notifications") or []) + fired
        data = {**data, "rules": rules,
                "notifications": notes[-MAX_NOTIFICATIONS:]}
    return data, fired


# --------------------------------------------------------------------------
# CRUD helpers
# --------------------------------------------------------------------------
def add_rule(data: dict, raw: dict, *, user_id: str,
             universe: Iterable[str]) -> tuple[dict, dict]:
    rule = validate_rule({**raw, "user_id": user_id}, universe, user_id=user_id)
    mine = [r for r in (data.get("rules") or []) if r.get("user_id") == user_id]
    if len(mine) >= MAX_RULES:
        raise AlertStudioError(f"حداکثر {MAX_RULES} قاعده برای هر کاربر مجاز است")
    rules = [r for r in (data.get("rules") or []) if r.get("id") != rule["id"]]
    rules.append(rule)
    return {**data, "rules": rules}, rule


def update_rule(data: dict, rule_id: str, patch: dict, *, user_id: str,
                universe: Iterable[str]) -> tuple[dict, dict]:
    rules = list(data.get("rules") or [])
    old = next((r for r in rules
                if r.get("id") == rule_id and r.get("user_id") == user_id), None)
    if old is None:
        raise AlertStudioError("قاعده‌ای با این شناسه نیست")
    merged = {**old}
    for k in ("name", "enabled", "cooldown_h", "when", "text"):
        if k in patch:
            merged[k] = patch[k]
    rule = validate_rule(merged, universe, user_id=user_id)
    rule["id"] = rule_id
    rule["created_at"] = old.get("created_at") or rule["created_at"]
    rule["last_fired_at"] = old.get("last_fired_at")
    rules = [rule if r.get("id") == rule_id else r for r in rules]
    return {**data, "rules": rules}, rule


def delete_rule(data: dict, rule_id: str, *, user_id: str) -> tuple[dict, bool]:
    rules = list(data.get("rules") or [])
    kept = [r for r in rules
            if not (r.get("id") == rule_id and r.get("user_id") == user_id)]
    return {**data, "rules": kept}, len(kept) != len(rules)


def mark_notifications(data: dict, *, user_id: str,
                       ids: list[str] | None = None,
                       all_read: bool = False) -> tuple[dict, int]:
    wanted = set(ids or [])
    changed = 0
    out = []
    for n in data.get("notifications") or []:
        if n.get("user_id") == user_id and not n.get("read"):
            if all_read or n.get("id") in wanted:
                n = {**n, "read": True}
                changed += 1
        out.append(n)
    return {**data, "notifications": out}, changed


def user_rules(data: dict, user_id: str) -> list[dict]:
    return [r for r in (data.get("rules") or []) if r.get("user_id") == user_id]


def user_notifications(data: dict, user_id: str, *,
                       unread_only: bool = False,
                       limit: int = 100) -> list[dict]:
    out = [n for n in (data.get("notifications") or [])
           if n.get("user_id") == user_id and (not unread_only or not n.get("read"))]
    return list(reversed(out[-max(1, min(int(limit), 300)):]))


def summary(data: dict, user_id: str) -> dict:
    rules = user_rules(data, user_id)
    notes = [n for n in (data.get("notifications") or []) if n.get("user_id") == user_id]
    return {"rules": len(rules), "enabled": sum(1 for r in rules if r.get("enabled", True)),
            "unread": sum(1 for n in notes if not n.get("read")),
            "notifications": len(notes)}
