"""Display-only Codal (کدال) disclosure feed.

This module fetches the public keyless search JSON once per request, filters it
locally to the symbols the user follows, and returns a narrow Persian DTO. It
does NOT touch the database, the news pipeline, the scorer, or any LLM. Codal
headlines are shown as information only — never as a signal or advice.

Policy: low rate, bounded timeout, at most two hosts × two attempts, no PDF
downloads, no credentials, no attempts to evade anti-bot controls. The last
successful snapshot is kept on disk; if upstream fails, the UI shows that
snapshot clearly marked stale rather than inventing rows or breaking the view.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import timedelta

import jdatetime
import requests

from live.config import ROOT, UNIVERSE

HOSTS = ("https://search.codal.ir/api/search/v2/q",
         "https://www.codal.ir/api/search/v2/q")
HEADERS = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/124 Safari/537.36"),
           "Accept": "application/json, text/plain, */*"}
TIMEOUT = (8, 20)
MAX_ATTEMPTS = 2
CACHE_FILE = ROOT / "runtime_config" / "codal_news_cache.json"
MIN_INTERVAL_S = 2.0
CACHE_TTL_S = 300.0
CACHE_MAX = 32
DISPLAY_LIMIT = 20
MAX_FOLLOWED = 8

_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_NOTICE = (
    "اخبار کدال فقط نمایش داده می شوند؛ بدون اثر بر رتبه بندی یا معامله "
    "و بدون توصیهٔ خرید یا فروش."
)
_EMPTY = "اخبار جدیدی برای نماد های مورد نظر در این بازه یافت نشد."
_EMPTY_ALL = (
    "بدون وارد کردن نماد، فقط تازه ترین اعلامیه های بازار نمایش داده می شود. "
    "برای دیدن اخبار نماد های خودتان، آنها را در فیلد «دنبال کردن نمادها» وارد کنید."
)
_FAILED = "دریافت اخبار کدال در حال حاضر ممکن است؛ لطفاً بعداً تلاش کنید."

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, dict]] = {}
_last_call: list[float] = [0.0]


def _digits(text) -> str:
    return str(text or "").translate(_DIGITS)


def _parse_jalali(text) -> str | None:
    """Jalali 'YYYY/MM/DD HH:MM:SS' -> ISO Gregorian date, or None."""
    value = _digits(text).strip()
    if not value:
        return None
    try:
        stamp = jdatetime.datetime.strptime(value, "%Y/%m/%d %H:%M:%S")
        return stamp.togregorian().date().isoformat()
    except (ValueError, TypeError):
        return None


def _params(from_day, to_day) -> dict:
    """Minimal query that actually returns letters.

    Codal treats a literal ``-1`` in the optional filters as a real filter and
    returns zero rows; ``YearEndToDate=-1`` and ``Length=20`` are rejected as
    invalid dates. Symbol filtering is done locally instead, so the upstream
    query only carries the date window and the harmless boolean switches.
    """
    return {
        "PageNumber": 1,
        "FromDate": from_day.strftime("%Y/%m/%d"),
        "ToDate": to_day.strftime("%Y/%m/%d"),
        "Audited": "true", "NotAudited": "true",
        "Consolidatable": "true", "NotConsolidatable": "true",
        "Childs": "true", "Mains": "true", "Publisher": "false",
        "search": "true",
    }


def _symbols(wanted) -> tuple[str, ...]:
    """Followed symbols only; empty means "show the newest market letters"."""
    if wanted is None:
        return ()
    if isinstance(wanted, str):
        raw = wanted.replace("،", ",").split(",")
    else:
        raw = [str(s) for s in wanted]
    picked = tuple(dict.fromkeys(s.strip() for s in raw
                                 if s.strip() in UNIVERSE))
    return picked[:MAX_FOLLOWED]


def _get_json(params: dict) -> list[dict]:
    """Polite upstream call with one alternate host and a bounded retry.

    `search.codal.ir` intermittently drops TLS from this network; `www.codal.ir`
    serves the same public endpoint. Trying both once, twice, is enough to ride
    out a transient failure without turning the UI into a retry storm.
    """
    last_error: Exception | None = None
    for _ in range(MAX_ATTEMPTS):
        for url in HOSTS:
            while True:
                with _lock:
                    now = time.monotonic()
                    wait = MIN_INTERVAL_S - (now - _last_call[0])
                    if wait <= 0:
                        _last_call[0] = now
                        break
                time.sleep(wait)
            try:
                response = requests.get(url, params=params, headers=HEADERS,
                                        timeout=TIMEOUT)
                response.raise_for_status()
                payload = response.json()
                letters = payload.get("Letters")
                if not isinstance(letters, list):
                    raise ValueError("unexpected response shape")
                return letters
            except Exception as exc:                            # noqa: BLE001
                last_error = exc
    raise RuntimeError(f"codal upstream unavailable: {last_error}")


def _load_disk_cache() -> dict:
    # Best effort: the on-disk snapshot is an optimisation, never a source of
    # truth. A read-only checkout, a sandbox that denies the path, or a
    # half-written file must all degrade to "no snapshot", not to an exception
    # that would be caught further up and misreported as an upstream failure.
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:                                           # noqa: BLE001
        return {}


def _save_disk_cache(items: list[dict], wanted: tuple[str, ...],
                     days: int, as_of: str) -> None:
    data = _load_disk_cache()
    key = "|".join([",".join(wanted) or "-", str(days), as_of])
    data[key] = {"items": items, "wanted": list(wanted), "days": days,
                 "as_of": as_of, "saved_at": time.time()}
    if len(data) > CACHE_MAX:
        for old in sorted(data, key=lambda k: data[k].get("saved_at", 0))[:-CACHE_MAX]:
            data.pop(old, None)
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:                                           # noqa: BLE001
        # Persisting the snapshot is a convenience for the *next* failure. If it
        # cannot be written, today's successful response is still correct, so
        # never let it turn a good fetch into a degraded one.
        pass


def _cached_fallback(wanted: tuple[str, ...], days: int,
                     error: str) -> dict | None:
    """Last successful snapshot, clearly marked stale. Never invented."""
    for entry in sorted(_load_disk_cache().values(),
                        key=lambda x: x.get("saved_at", 0), reverse=True):
        if (tuple(entry.get("wanted") or ()) != wanted
                or int(entry.get("days") or 0) != days):
            continue
        items = entry.get("items") or []
        return {
            "ok": True, "view": "codal_news", "symbols": list(wanted),
            "days": days, "from_jalali": "", "to_jalali": "",
            "items": items[:DISPLAY_LIMIT], "total": len(items),
            "truncated": len(items) > DISPLAY_LIMIT,
            "as_of": entry.get("as_of") or "", "notice": _NOTICE,
            "empty_message": "", "degraded": True, "stale": True,
            "error": _FAILED, "detail": error,
        }
    return None


def _project(letter: dict) -> dict:
    published = letter.get("PublishDateTime") or letter.get("SentDateTime")
    iso = _parse_jalali(published)
    return {
        "tracing_no": str(letter.get("TracingNo") or ""),
        "symbol": str(letter.get("Symbol") or "").strip(),
        "company_name": str(letter.get("CompanyName") or ""),
        "title": str(letter.get("Title") or ""),
        "letter_code": str(letter.get("LetterCode") or ""),
        "sent_at_jalali": _digits(letter.get("SentDateTime")),
        "published_at_jalali": _digits(published),
        "published_at": iso,
        "url": str(letter.get("Url") or ""),
        "has_html": bool(letter.get("HasHtml")),
        "has_excel": bool(letter.get("HasExcel")),
        "has_pdf": bool(letter.get("HasPdf")),
    }


def _degraded(days: int, today, error: str,
              symbols: tuple[str, ...] = ()) -> dict:
    start = today - timedelta(days=days)
    return {
        "ok": False, "view": "codal_news", "symbols": list(symbols), "days": days,
        "from_jalali": start.strftime("%Y/%m/%d"),
        "to_jalali": today.strftime("%Y/%m/%d"),
        "items": [], "total": 0, "truncated": False,
        "as_of": today.isoformat(), "notice": _NOTICE,
        "empty_message": "", "degraded": True, "stale": False,
        "error": _FAILED, "detail": error,
    }


def fetch_news(symbols=None, days: int = 7) -> dict:
    """Fetch and project recent disclosures. Never raises on upstream errors."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise ValueError("days: must be an integer")
    if not 1 <= days <= 30:
        raise ValueError("days: must be 1..30")

    wanted = _symbols(symbols)
    today = jdatetime.date.today()
    start = today - timedelta(days=days)
    key = (wanted, days, today.isoformat())
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return dict(hit[1])

    result = None
    try:
        newest: dict[str, dict] = {}
        if wanted:
            # Codal has no multi-symbol filter: a literal "-1" or a comma list
            # returns zero rows. Query each followed symbol, capped and paced.
            for sym in wanted:
                params = _params(start, today)
                params["Symbol"] = sym
                for letter in _get_json(params):
                    if not isinstance(letter, dict):
                        continue
                    item = _project(letter)
                    tracing = item["tracing_no"] or item["title"]
                    previous = newest.get(tracing)
                    if previous is None or (item["published_at"] or "") > \
                            (previous["published_at"] or ""):
                        newest[tracing] = item
        else:
            for letter in _get_json(_params(start, today)):
                if isinstance(letter, dict):
                    item = _project(letter)
                    newest[item["tracing_no"] or item["title"]] = item
        ordered = sorted(newest.values(),
                         key=lambda x: (x["published_at"] or "", x["tracing_no"]),
                         reverse=True)
        total = len(ordered)
        items = ordered[:DISPLAY_LIMIT]
        empty = (_EMPTY if wanted else _EMPTY_ALL) if not items else ""
        result = {
            "ok": True, "view": "codal_news", "symbols": list(wanted),
            "days": days, "from_jalali": start.strftime("%Y/%m/%d"),
            "to_jalali": today.strftime("%Y/%m/%d"),
            "items": items, "total": total,
            "truncated": total > len(items),
            "as_of": today.isoformat(), "notice": _NOTICE,
            "empty_message": empty,
            "degraded": False, "stale": False, "error": "",
        }
        _save_disk_cache(items, wanted, days, today.isoformat())
    except (requests.RequestException, ValueError, TypeError, KeyError,
            RuntimeError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        result = _cached_fallback(wanted, days, error) or \
            _degraded(days, today, error, wanted)
    except Exception as exc:                                      # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        result = _cached_fallback(wanted, days, error) or \
            _degraded(days, today, error, wanted)

    if result["ok"]:
        with _lock:
            if len(_cache) >= CACHE_MAX:
                oldest = min(_cache, key=lambda k: _cache[k][0])
                _cache.pop(oldest, None)
            _cache[key] = (time.monotonic(), dict(result))
    return result


# ---------------------------------------------------------------------------
# Letter detail (opt-in click)
# ---------------------------------------------------------------------------

from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        text = " ".join(str(data).split())
        if not text:
            return
        if self._in_title:
            self.title += text
        elif not self._skip:
            self.parts.append(text)


def _sentence_clip(text: str, limit: int) -> tuple[str, bool]:
    """Clip at a finished sentence instead of cutting a word in half."""
    if len(text) <= limit:
        return text, False
    part = text[:limit]
    marks = list(re.finditer(r"[.!?؟]", part))
    if marks and len(part) - marks[-1].end() <= 40:
        return text[:marks[-1].end()].rstrip(), True
    return part.rstrip() + "…", True


def letter_detail(url: str, limit: int = 30000) -> dict:
    """Fetch one public Codal letter and return readable text.

    Only codal.ir /Reports/ URLs are accepted. No credentials, no PDF
    downloads, no retries. If the page is unreachable, the caller still has the
    headline and the original link.
    """
    raw = str(url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        raise ValueError("url: invalid scheme")
    if parsed.netloc and parsed.netloc not in ("codal.ir", "www.codal.ir"):
        raise ValueError("url: only codal.ir is allowed")
    path = parsed.path or ""
    if not path.startswith("/Reports/"):
        raise ValueError("url: not a Codal report")
    absolute = raw if parsed.netloc else urljoin("https://www.codal.ir", raw)

    last_error = None
    for candidate in (absolute, absolute.replace("https://", "http://", 1)):
        try:
            response = requests.get(candidate, headers=HEADERS, timeout=(3.05, 15),
                                    allow_redirects=True)
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code}"
                continue
            response.encoding = response.encoding or "utf-8"
            parser = _VisibleText()
            parser.feed(response.text)
            text = "\n".join(parser.parts).strip()
            if not text:
                last_error = "empty page"
                continue
            cap = max(500, min(int(limit), 50000))
            clipped, truncated = _sentence_clip(text, cap)
            return {
                "ok": True, "view": "codal_letter", "url": candidate,
                "title": parser.title.strip() or "اعلامیهٔ کدال",
                "text": clipped, "truncated": truncated,
                "chars": len(text), "notice": _NOTICE, "error": "",
            }
        except Exception as exc:                              # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"[:160]
    return {"ok": False, "view": "codal_letter", "url": absolute,
            "title": "", "text": "", "truncated": False, "chars": 0,
            "notice": _NOTICE, "error": last_error or _FAILED}
