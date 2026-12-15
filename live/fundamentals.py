"""Display-only fundamentals (EPS and P/E) read from Codal forecast letters.

The same contract as `live/codal.py`: a public keyless fetch, local filtering,
a disk snapshot when upstream fails, and honest degradation instead of
invented numbers. Nothing here touches the database write path, the scorer,
or the advisor — a P/E on screen is information, not a signal.

Where the number comes from
---------------------------
Codal's «گزارش پیش بینی درآمد هر سهم» letters carry a per-share profit table.
The search JSON has no numbers (docs/phase15: financial-statement numbers need
an HTML parse per letter), so the pipeline is:

    search (symbol-scoped, best effort)  ->  newest forecast letter
    letter HTML via codal.letter_detail  ->  visible text
    `_extract_eps` on that text          ->  the after-tax per-share line
    P/E                                  ->  last close / EPS (forward)

P/E is therefore *forward* P/E on the forecast, and it is labelled that way.
A loss-making or missing EPS yields `pe: null` with a `reason`, never a made-up
ratio.

Politeness and failure
----------------------
One search per symbol, at most one letter read per new letter, and a disk
cache per symbol (letters are immutable, so a symbol is re-searched only once
a day or when `days` changes). An overall time budget stops the loop instead
of letting an unreachable upstream turn the view into a minute of waiting;
symbols not reached are reported in `skipped`, not as zeros.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone

import jdatetime

from live import codal
from live.config import ROOT, UNIVERSE

# A symbol-scoped search plus a couple of letter reads costs seconds each;
# 12 symbols is a realistic card, 24 an explicit ask. Both are capped so one
# click cannot turn into a small scraping run.
MAX_SYMBOLS = 12
MAX_SYMBOLS_EXPLICIT = 24
# Market-wide fallback pages (20 letters each, docs/phase15) when the scoped
# search returns nothing for a symbol. Bounded twice: here and by the budget.
MAX_PAGES = 10
DAYS_DEFAULT = 400
DAYS_MIN, DAYS_MAX = 30, 730
BUDGET_S = 45.0
CACHE_FILE = ROOT / "runtime_config" / "fundamentals_cache.json"
CACHE_TTL_S = 24 * 3600.0

NOTICE = (
    "EPS از اطلاعیه های پیش بینی درآمد هر سهم کدال خوانده می شود و P/E با "
    "آخرین قیمت روز محاسبه شده است؛ فقط نمایش داده است، بدون توصیهٔ خرید "
    "یا فروش."
)
_EMPTY = "اطلاعیه پیش بینی درآمدی برای این نماد در بازه انتخابی یافت نشد."

_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# A number inside a Persian table row: ASCII/Persian digits, thousands
# separators (, and U+066C), optional decimal (./U+066B). Persian digits are
# `\d` in Python 3, so the same pattern reads both scripts.
_NUM_RE = re.compile(r"\d[\d,\u066c\s]*(?:[.\u066b]\d+)?")


def _digits(text) -> str:
    return str(text or "").translate(_DIGITS)


def _norm(text) -> str:
    """Lower-friction form for matching: ASCII digits, spaces, Persian letters."""
    value = _digits(text).replace("\u200c", " ")
    value = value.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")
    return re.sub(r"\s+", " ", value).strip()


def _is_forecast_title(title) -> bool:
    """True for the letters that carry a per-share profit table."""
    text = _norm(title).lower()
    if "پیش بینی" not in text:
        return False
    return ("درآمد هر سهم" in text) or ("عملکرد" in text) or ("eps" in text)


def _last_number(line: str) -> float | None:
    """Last number on a line, negative when wrapped in parentheses."""
    matches = list(_NUM_RE.finditer(line))
    if not matches:
        return None
    match = matches[-1]
    raw = _digits(match.group()).replace(",", "").replace("\u066c", "")
    raw = raw.replace("\u066b", ".").replace(" ", "").strip()
    if not raw or raw in {".", "-"}:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    before = line[:match.start()].rstrip()
    if before.endswith("(") or (before and before[-1] == "\u066c"):
        value = -value
    return value


def _is_number_only(line: str) -> bool:
    """A line that is just a value — the table cell under a label row."""
    return bool(re.fullmatch(r"-?[\d\u066c\u066b,.()\s]+", line.strip()))


def _extract_eps(text: str) -> tuple[float | None, str]:
    """The after-tax per-share number from a letter's visible text.

    Priority is the accounting order: net after tax first, then any «خالص»
    per-share line, then a tax mention, then a literal EPS row. When the label
    and the value sit in separate cells (each on its own line after HTML to
    text), the value line under the label is used. Returns (value, evidence
    line) so the UI can show what the number was read from.
    """
    lines = [_norm(line) for line in str(text or "").splitlines()]
    rules = (
        lambda line: "پس از کسر مالیات" in line and "هر سهم" in line,
        lambda line: "خالص" in line and "هر سهم" in line,
        lambda line: "مالیات" in line and "هر سهم" in line,
        lambda line: "eps" in line.lower(),
    )
    for rule in rules:
        for index, line in enumerate(lines):
            if not rule(line):
                continue
            value = _last_number(line)
            evidence = line
            if value is None and index + 1 < len(lines):
                nxt = lines[index + 1].strip()
                if _is_number_only(nxt):
                    value = _last_number(nxt)
                    evidence = f"{line} {nxt}".strip()
            if value is not None:
                return value, evidence[:160]
    return None, ""


def _params(from_day, to_day, symbol: str | None = None) -> dict:
    """Codal's proven date-window query, optionally symbol-scoped.

    The search API is documented (docs/phase15) to filter by letter type and
    company state; a symbol key is a best-effort scope that servers which do
    not know it simply ignore. The local title/symbol filter in
    `_best_forecast` is the real guarantee either way.
    """
    params = codal._params(from_day, to_day)
    if symbol:
        params["Symbol"] = symbol
        params["q"] = symbol
    return params


def _search(symbol: str, days: int) -> list[dict]:
    today = jdatetime.date.today()
    start = today - timedelta(days=days)
    return codal._get_json(_params(start, today, symbol))


def _market_forecasts(days: int, deadline: float) -> list[dict]:
    """Newest market-wide forecast letters, shared by every symbol in a call."""
    today = jdatetime.date.today()
    start = today - timedelta(days=days)
    out: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        if time.monotonic() >= deadline:
            break
        params = codal._params(start, today)
        params["PageNumber"] = page
        letters = codal._get_json(params)
        if not letters:
            break
        out.extend(letter for letter in letters
                   if _is_forecast_title(letter.get("Title")))
    return out


def _best_forecast(letters: list[dict], symbol: str) -> dict | None:
    """Newest forecast letter for one symbol, by PUBLISHED stamp."""
    mine = [letter for letter in letters
            if str(letter.get("Symbol") or "").strip() == symbol
            and _is_forecast_title(letter.get("Title"))]
    if not mine:
        return None

    def published(letter: dict) -> str:
        stamp = letter.get("PublishDateTime") or letter.get("SentDateTime")
        return codal._parse_jalali(stamp) or ""

    return max(mine, key=published)


def _detail(url: str) -> dict:
    """Letter HTML as visible text; codal.letter_detail owns the URL policy."""
    return codal.letter_detail(str(url or ""), limit=50000)


def _latest_close(symbol: str) -> tuple[float | None, str | None]:
    """Last traded close and its session, from the local store (no network)."""
    from live import db as db_mod

    con = db_mod.connect()
    try:
        row = con.execute(
            "SELECT b.close, b.d_even FROM bars_daily b"
            " JOIN instruments i ON i.ins_code = b.ins_code"
            " WHERE i.symbol = ? ORDER BY b.d_even DESC LIMIT 1",
            (symbol,)).fetchone()
    finally:
        con.close()
    if not row or row["close"] is None:
        return None, None
    stamp = str(row["d_even"])
    return float(row["close"]), f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"


def _symbols(wanted) -> list[str]:
    """Requested symbols in UNIVERSE order, capped; None means the default card."""
    if wanted is None:
        return list(UNIVERSE[:MAX_SYMBOLS])
    if isinstance(wanted, str):
        raw = wanted.replace("،", ",").split(",")
    else:
        raw = [str(item) for item in wanted]
    picked = list(dict.fromkeys(
        item.strip() for item in raw if item.strip() in UNIVERSE))
    return picked[:MAX_SYMBOLS_EXPLICIT]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_cache() -> dict:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(data: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1,
                                  sort_keys=True), encoding="utf-8")
        tmp.replace(CACHE_FILE)
    except OSError:
        # An unwritable cache costs a re-fetch later, never a failed view.
        pass


def _fresh(entry: dict | None, days: int) -> bool:
    if not entry or entry.get("days") != days:
        return False
    try:
        checked = datetime.fromisoformat(str(entry.get("checked_at")))
    except (TypeError, ValueError):
        return False
    return (datetime.now(timezone.utc) - checked).total_seconds() < CACHE_TTL_S


def _item(symbol: str, entry: dict, close: float | None, session: str | None,
          *, stale: bool = False, degraded: bool = False,
          error: str = "") -> dict:
    """One symbol's row. `pe` is null with a reason, never an invented ratio."""
    eps = entry.get("eps")
    reason = entry.get("reason")
    pe = None
    if eps is not None:
        if eps <= 0:
            reason = "loss_making"
        elif not close:
            reason = "no_price"
        else:
            pe = round(close / eps, 1)
    elif degraded and not reason:
        reason = "unavailable"
    return {
        "symbol": symbol,
        "eps": eps,
        "eps_line": entry.get("eps_line") or "",
        "pe": pe,
        "close": close,
        "session": session,
        "letter": entry.get("letter"),
        "reason": reason,
        "stale": stale,
        "degraded": degraded,
        "error": error,
    }


def fetch(symbols=None, days: int = DAYS_DEFAULT) -> dict:
    """EPS/P-E for the requested symbols. Never raises on upstream errors."""
    days = int(days)
    if not DAYS_MIN <= days <= DAYS_MAX:
        raise ValueError(f"days: must be {DAYS_MIN}..{DAYS_MAX}")
    wanted = _symbols(symbols)

    cache = _load_cache()
    changed = False
    deadline = time.monotonic() + BUDGET_S
    items: list[dict] = []
    skipped: list[str] = []
    errors: list[str] = []
    market_pool: list[dict] | None = None

    for symbol in wanted:
        entry = cache.get(symbol)
        close, session = _latest_close(symbol)
        if _fresh(entry, days):
            items.append(_item(symbol, entry, close, session))
            continue
        if time.monotonic() >= deadline:
            skipped.append(symbol)
            if entry:
                items.append(_item(symbol, entry, close, session, stale=True))
            else:
                items.append(_item(symbol, {}, close, session,
                                   degraded=True, error="time budget"))
            continue
        try:
            letter = _best_forecast(_search(symbol, days), symbol)
            if letter is None:
                # Shared market-wide pages: cheap, and it fills many symbols
                # at once while forecast season is running.
                if market_pool is None:
                    market_pool = _market_forecasts(days, deadline)
                letter = _best_forecast(market_pool, symbol)
            if letter is None:
                entry = {"eps": None, "eps_line": "", "letter": None,
                         "reason": "no_forecast", "checked_at": _now(),
                         "days": days}
                cache[symbol] = entry
                changed = True
            else:
                detail = _detail(letter.get("Url") or "")
                if not detail.get("ok"):
                    # A fetch failure is not a fact about the company: report
                    # it now, do not freeze it into the cache for a day.
                    error = str(detail.get("error") or "letter unreadable")[:160]
                    errors.append(error)
                    items.append(_item(symbol, entry or {}, close, session,
                                       stale=bool(entry), degraded=True,
                                       error=error))
                    continue
                eps, line = _extract_eps(detail.get("text"))
                entry = {
                    "eps": eps,
                    "eps_line": line,
                    "reason": None if eps is not None else "no_eps",
                    "letter": {
                        "title": _digits(letter.get("Title")),
                        "url": str(letter.get("Url") or ""),
                        "published_at": codal._parse_jalali(
                            letter.get("PublishDateTime")
                            or letter.get("SentDateTime")),
                    },
                    "checked_at": _now(),
                    "days": days,
                }
                cache[symbol] = entry
                changed = True
        except Exception as exc:                            # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"[:160]
            errors.append(error)
            if entry:
                items.append(_item(symbol, entry, close, session,
                                   stale=True, error=error))
            else:
                items.append(_item(symbol, {}, close, session,
                                   degraded=True, error=error))
            continue
        items.append(_item(symbol, entry, close, session))

    if changed:
        _save_cache(cache)

    fresh_eps = any(row["eps"] is not None and not row["stale"] for row in items)
    degraded = bool(errors) and not fresh_eps
    return {
        "ok": True,
        "view": "fundamentals",
        "symbols": wanted,
        "items": items,
        "skipped": skipped,
        "as_of": datetime.now(timezone.utc).date().isoformat(),
        "empty_message": _EMPTY,
        "stale": any(row["stale"] for row in items),
        "degraded": degraded,
        "notice": NOTICE,
        "error": (errors[0] if degraded else ""),
        "detail": "; ".join(errors[:3])[:400],
    }
