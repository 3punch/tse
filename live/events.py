"""News → structured event extraction.

Two interchangeable backends, same output shape:

  lexicon   rule-based, works today, no model required
  llm       a local GGUF through llama-cpp-python, used automatically when a
            model file is present

Why both: the LLM cannot be downloaded on this network right now (every mirror
fails), and the news pipeline should not be blocked on that. The lexicon backend
produces the same JSON, so `events` fills up from day one and switching backends
later is a config change, not a rewrite.

Why events and not a sentiment score: the research already tested sentiment and
it made things worse — IC fell 0.159 → 0.114. A continuous score told the model
"a bit positive" about a war headline. A discrete event is a fact you can write
a rule against. The direction field here is the weakest part and is marked as
such; the event *type* and the *symbol* are the reliable outputs.

    python -m live.events --selftest
    python -m live.events --run          # extract from news_raw into events
    python -m live.events --backend llm  # force the model path
"""

from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from functools import lru_cache
from pathlib import Path

import requests

from live import db
import logging

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Persian financial event lexicon
# ---------------------------------------------------------------------------
# direction is the sign of the expected effect on the *stock*, not on the news
# tone. It is a prior, not a measurement — every event row records the backend
# that produced it so lexicon-sourced directions can be scored separately.
EVENT_RULES: list[dict] = [
    {
        "type": "capital_increase",
        "triggers": ["افزایش سرمایه", "تجدید ارزیابی", "سرمایه اسمی"],
        "direction": "positive",
        "magnitude": "large",
        "note": "revaluation-driven increases raise book value; cash injections dilute",
    },
    {
        "type": "dividend",
        "triggers": ["سود نقدی", "تقسیم سود", "مجمع عمومی", "مجمع سالانه",
                     "مجمع فوق العاده", "dps"],
        "direction": "positive",
        "magnitude": "medium",
        "note": "",
    },
    {
        "type": "earnings",
        "triggers": ["صورت مالی", "سود خالص", "زیان انباشته", "گزارش ماهانه",
                     "گزارش فعالیت", "eps"],
        "direction": "neutral",
        "magnitude": "medium",
        "note": "sign depends on the number, which the lexicon cannot read",
    },
    {
        "type": "halt",
        "triggers": ["توقف نماد", "بازگشایی نماد", "نماد بسته", "تعلیق",
                     "متوقف", "توقف", "بازگشایی"],
        "direction": "neutral",
        "magnitude": "large",
        "note": "blocks execution entirely — the strongest tradability signal",
    },
    {
        "type": "price_limit",
        "triggers": ["صف خرید", "صف فروش", "دامنه نوسان", "بازگشایی پس از"],
        "direction": "neutral",
        "magnitude": "medium",
        "note": "queue state, not direction",
    },
    {
        "type": "offering",
        "triggers": ["عرضه اولیه", "پذیره نویسی", "حق تقدم", "عرضه صندوق"],
        "direction": "neutral",
        "magnitude": "medium",
        "note": "",
    },
    {
        "type": "sanction",
        "triggers": ["تحریم", "قطعنامه", "دفتر تحریم", "ofac"],
        "direction": "negative",
        "magnitude": "large",
        "note": "macro, hits the whole market rather than one name",
    },
    {
        "type": "war",
        "triggers": ["جنگ", "حمله موشکی", "موشک", "تنش نظامی", "درگیری نظامی"],
        "direction": "negative",
        "magnitude": "large",
        "note": "the category that dominated the old English corpus",
    },
    {
        "type": "currency",
        "triggers": ["دلار", "ارز", "نرخ ارز", "بازار آزاد", "نرخ دلار"],
        "direction": "positive",
        "magnitude": "medium",
        "note": "a weaker rial lifts exporter earnings and gold-linked names",
    },
    {
        "type": "gold",
        "triggers": ["طلا", "سکه", "انس", "شمش", "مثقال"],
        "direction": "positive",
        "magnitude": "medium",
        "note": "",
    },
    {
        "type": "rate",
        "triggers": ["نرخ بهره", "بانک مرکزی", "سیاست پولی", "نرخ سود"],
        "direction": "negative",
        "magnitude": "medium",
        "note": "higher rates compete with equity",
    },
    {
        "type": "legal_flow",
        "triggers": ["حقیقی", "حقوقی", "خرید حقوقی", "فروش حقوقی"],
        "direction": "neutral",
        "magnitude": "small",
        "note": "",
    },
]

# Symbols come from live.config; aliases are the short forms that appear in text.
SYMBOL_ALIASES = {
    "فولاد": ["فولاد", "فولاد مبارکه", "فولاد مباركه"],
    "خودرو": ["خودرو", "ایران خودرو", "خودروسازی"],
    "شپنا": ["شپنا", "پالایش نفت اصفهان"],
    "شبندر": ["شبندر", "بندرعباس"],
    "شتران": ["شتران", "پالایش نفت تهران"],
    "شستا": ["شستا", "سرمایه گذاری تامین"],
    "تاپیکو": ["تاپیکو"],
    "فارس": ["فارس", "پتروشیمی فارس"],
    "فملی": ["فملی", "ملی صنایع مس"],
    "مارون": ["مارون", "پتروشیمی مارون"],
    "میدکو": ["میدکو", "توسعه معادن", "خاورمیانه معدنی"],
    "وامید": ["وامید"],
    "وبملت": ["وبملت", "بانک ملت"],
    "وغدیر": ["وغدیر", "غدیر"],
    "پارس": ["پارس", "پتروشیمی پارس"],
    "پارسان": ["پارسان"],
    "کچاد": ["کچاد", "چادرملو"],
    "کگل": ["کگل", "گل گهر"],
    "کگهر": ["کگهر", "گهر زمین"],
    "بپاس": ["بپاس", "بیمه پاسارگاد"],
}


def _normalise(text: str) -> str:
    """Fold Arabic/Persian variants so matching is not defeated by spelling."""
    t = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", "")
    t = re.sub(r"[إأٱآ]", "ا", t)
    t = re.sub(r"\s+", " ", t).lower()
    # Half-spaces are written as real spaces now. Fold the common plural and
    # compounds back onto the stem so "خودرو های" is not mistaken for the
    # standalone ticker "خودرو" (the old ZWNJ gave this for free).
    # Only the plural enclitic is folded; folding verbs such as " شد" breaks
    # the lexicon patterns that look for the standalone word.
    t = re.sub(r"\s+ها(ی|یی)?(?=\s|$)", r"ها\1", t)
    return t


def _content_fingerprint(text: str) -> str:
    """Fingerprint the same text prefix that `events.text` stores.

    Used only to stop one syndicated story being counted several times; it
    never modifies the source record or its provenance.
    """
    import hashlib
    return hashlib.sha256(
        _normalise(str(text or "")[:500]).encode("utf-8")).hexdigest()


# Persian letters, for word-boundary checks. Without this, substring matching
# produces garbage: "ارز" matches inside "ارزیابی" and "طلا" matches inside
# "اطلاعات", so a halt announcement gets tagged as a gold event. Both were real
# false positives in the first selftest run.
_PERSIAN = r"\u0600-\u06FF"
_WORD = {}


def _has_word(text: str, term: str) -> bool:
    """True if `term` appears as a whole word/phrase, not inside a longer word."""
    key = term
    if key not in _WORD:
        _WORD[key] = re.compile(
            rf"(?<![{_PERSIAN}]){re.escape(term)}(?![{_PERSIAN}])")
    return _WORD[key].search(text) is not None


def match_symbols(text: str) -> list[str]:
    t = _normalise(text)
    hits = []
    for sym, aliases in SYMBOL_ALIASES.items():
        for a in aliases:
            if _has_word(t, _normalise(a)):
                hits.append(sym)
                break
    return hits


# ---------------------------------------------------------------------------
# Relevance gate
# ---------------------------------------------------------------------------
# Without this, the extractor fires on the whole news firehose: a charity
# report quoting a rial figure, a crime story with the word "درگیری", a
# football match. Measured on 210 live RSS items, the ungated lexicon produced
# 56 events of which the currency bucket was 18/18 false positives. Gating first
# and extracting second is what makes the output usable as a trading filter.
MARKET_TERMS = [
    "بورس", "فرابورس", "سهام", "شاخص کل", "بازار سرمایه", "نماد",
    "صندوق", "عرضه اولیه", "پذیره نویسی", "حق تقدم", "کدال", "codal",
    "سازمان بورس", "بورس کالا", "بازار پایه", "معاملات", "کارگزاری",
    "دلار", "نرخ ارز", "طلا", "سکه", "انس", "شمش",
    "افزایش سرمایه", "سود نقدی", "مجمع", "صورت مالی",
    # macro risk: these move the whole market even with no ticker in the text
    "تحریم", "جنگ", "موشک", "تنش", "نفت", "پتروشیمی", "اوپک",
    "نرخ بهره", "بانک مرکزی", "تورم", "بودجه",
]


def is_market_relevant(text: str) -> bool:
    """True if the text names a universe symbol or speaks about the market."""
    t = _normalise(text)
    if match_symbols(text):
        return True
    return any(_has_word(t, _normalise(term)) for term in MARKET_TERMS)


# ---------------------------------------------------------------------------
# Ollama backend
# ---------------------------------------------------------------------------
# Preferred over llama-cpp: Ollama is already serving qwen3.5:4b on this machine,
# so there is no GGUF to download and no wheel to build. Measured 1.4-1.7 s per
# headline with thinking disabled.
#
# `think: false` is not optional. Qwen3.5 writes a reasoning trace before the
# answer; with a small num_predict the trace consumes the whole budget and the
# content comes back empty. That looked exactly like a broken model.
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")

# Minimum confidence for a model-produced *display* link. Deliberately higher
# than the strict lexicon's 0.55: a wrong label in a news tab is still a lie,
# and the model must prove the word is the headline's subject, not a passing
# unit or an ordinary noun.
LINK_MIN_CONFIDENCE = float(os.environ.get("TSE_LINK_MIN_CONFIDENCE", "0.70"))

# Shared by the live extraction prompt and the one-time relink command. These
# are the two confirmed false-positive modes from production: «خودرو» as an
# ordinary noun, and «دلار» as the unit of an oil price.
LINK_RULES = """قواعد پیوند نماد (فقط برای نمایش):
- دو نوع پیوند مجاز است: (۱) مستقیم: خبر صریحاً دربارهٔ همان company/nماد است؛ (۲) صنعتی: خبر دربارهٔ صنعت، کالا یا رویدادی است که بهطور مادی بر شرکتهای آن صنعت اثر میگذارد. در نوع دوم چند نماد همان صنعت مجازاند.
- سوژهٔ اصلی خبر مهم است. «تیم فوتبال فولاد»، «باشگاه فولاد» یا «استان فارس» نماد بورسی نیستند. کلمهای که بهصورت تصادفی در متن آمده باشد کافی نیست.
- «خودرو» تنها وقتی نماد است که خبر صریحاً درباره شرکت خودروساز یا نماد بورسی باشد یا کنار آن «نماد»، «سهم»، «بورس» بیاید. «خودروهای برقی»، «صنعت خودرو»، «خودروساز» و «فروش خودرو» بهتنهایی نمادselfرو نیستند.
- «فارس»، «پارس»، «شتران»، «تاپیکو»، «بپاس»، «مارون» و «وامید» هم کلمات جغرافیایی/عادیاند (استان فارس، پارس جنوبی، شتران اتوبوس). بدون «نماد»، «سهم»، «بورس» یا نام کامل company کنارشان، نماد نده.
- «دلار» وقتی واحد پول در قیمت است (مثل «نفت به ۸۸ دلار رسید» یا «۳۰۰۰ دلار») نماد USD نیست. USD تنها وقتی است که خبر درباره نرخ دلار برابر ریال یا بازار ارز ایران باشد: «دلار آزاد»، «نرخ دلار»، «قیمت دلار»، «بازار ارز».
- «سکه امامی» معادل طلای ۱۸ عیار (GOLD) نیست. GOLD فقط برای «طلای ۱۸ عیار» یا «قیمت طلا» است.
- اقتصاد جهانی و صنعت: اگر حمله، تحریم، کاهش عرضه یا تغییر قیمت کالایی رخ دهد که صنعت بورسی داخل کشور را بهطور مادی تحت تأثیر قرار میدهد (مثل حمله به کارخانهٔ فولاد، تحریم مس، بستهشدن پالایشگاه)، نمادهای آن صنعت را بده و impact را positive/negative/unknown تعیین کن. جهت را حدس نزن؛ اگر نامشخص است unknown بده.
- اگر رویداد سیستمیک است (جنگ، تحریم گسترده، بحران ارز، رکود جهانی) که بهطور مادی بر اکثر صنایع اثر میگذارد، میتوانی هر تعداد از نمادهای مجاز را بدهی؛ حتی نزدیک به تمام نمادها. خودت تشخیص بده و تک تک نمادهای تحت تأثیر را بده.
- اگر رویداد صنعتی است، تمام نمادهای همان صنعت را بده، نه فقط یکی دو تا.
- اگر مطمئن نیستی خالی بده. دلیل ننویس؛ فقط symbol، confidence و impact بده."""

LINK_EXAMPLES = """نمونههای قطعی:
- «تیم فوتبال فولاد اصفهان باخت» -> []
- «آمریکا کارخانه فولاد مبارکه اصفهان را زد» -> فولاد (مستقیم، negative), فخوز, کاوه, کچاد, کگل (غیرمستقیم صنعتی؛ impact هرکدام را با دلیل خودت تعیین کن)
- «قیمت نفت به ۸۸ دلار رسید» -> USD مطلقاً نماد نیست؛ اگر اثر مادی بر پالایشگاهها دیدی شبندر/شپنا/شتران بده، در غیر این صورت خالی.
- «فروش خودروهای برقی تهران» -> [] مگر صریحاً ایران خودرو/سایپا.
- «جنگ گستردهای تمام بازار را تحت تأثیر قرار داد» -> تقریباً تمام نمادها مجازاند؛ impact هرکدام را با دلیل کوتاه تعیین کن.
"""

@lru_cache(maxsize=1)
def symbol_context() -> str:
    """Compact sector/business context for every allowed symbol."""
    import json as _json
    from live.config import ROOT

    path = ROOT / "configs" / "symbol_profiles.json"
    if not path.exists():
        return ""
    try:
        profiles = _json.loads(path.read_text(encoding="utf-8")).get("symbols", {})
    except Exception:                                    # noqa: BLE001
        return ""
    lines = []
    for sym, p in profiles.items():
        sector = str(p.get("sector") or "").strip()
        summary = " ".join(str(p.get("summary") or "").split())[:70]
        if sector or summary:
            lines.append(f"- {sym}: {sector} | {summary}")
    return "\n".join(lines)


SYS_PROMPT = """تحلیلگر بازار سرمایه ایران هستی. فقط JSON بده، بدون توضیح.

معیار «مرتبط» بودن را دقیق رعایت کن:
مرتبط است اگر خبر بتواند قیمت سهام یا شاخص را جابهجا کند:
- هر خبر مستقیم درباره بورس، سهام، نماد، شاخص، صندوق، عرضه، کدال
- هر خبر کلان اقتصادی: ارز، دلار، طلا، تورم، نرخ بهره، بودجه، نفت، پتروشیمی
- هر خبر امنیتی و سیاسی که ریسک کل بازار را عوض میکند: جنگ، حمله، رزمایش،
  تحریم، تنش منطقهای، هشدار امنیتی، مذاکرات هستهای

نامرتبط است اگر صرفاً اداری، رفاهی، ورزشی، فرهنگی یا تشریفاتی است:
- پرداخت مطالبات، وام کشاورزان، طرحهای عمرانی محلی
- دیدار و سفر تشریفاتی، گفتگوی تلفنی دیپلماتیک بدون نتیجه اقتصادی
- حوادث، جنایت، ورزش، هوا

اگر خبر به بازار سرمایه ایران مربوط نیست، دقیقاً برگردان:
{"relevant": false, "symbols": []}

اگر مربوط است:
{"relevant": true, "event_type": "...", "symbol": null, "direction": "...",
 "confidence": 0.0,
 "symbols": [{"symbol": "...", "confidence": 0.0-1.0,
              "impact": "positive|negative|unknown"}]}

event_type یکی از: capital_increase, dividend, earnings, halt, price_limit,
offering, sanction, war, currency, gold, rate, legal_flow, market_move, other
قاعده capital_increase: فقط افزایش سرمایه ثبتشده شرکت (افزایش سرمایه، تجدید ارزیابی داراییها، سهام جایزه). هرگز آنرا برای «افزایش ظرفیت»، «افزایش تولید»، «بشکه در روز» یا گسترش عملیاتی استفاده نکن؛ آن موارد otherاند.
direction یکی از: positive, negative, neutral

قاعده مهم برای symbol: فقط یکی از نمادهای فارسی زیر را برگردان، دقیقاً همانطور که نوشته شده:
{tickers}
همچنین GOLD و USD مجازاند. اگر خبر به هیچکدام مربوط نیست، symbol را null بگذار. هرگز نماد را به لاتین ننویس.

اطلاعات صنعت و کسبوکار نمادها (برای تشخیص پیوند غیرمستقیم):
{context}

{focus_rules}

{examples}
"""

_OLLAMA_TTL = 300.0
_OLLAMA_STATE: dict = {"ok": None, "ts": 0.0, "reason": ""}

# --- Inference timing -------------------------------------------------------
# Measured on the deployed host (Phase 3D): CPU-only cold load of qwen3.5:4b is
# ~52 s, warm inference ~11 s/headline, warm probe ~0.26 s. The old 20 s probe
# timeout was shorter than the load itself, so Ollama aborted the load when the
# client hung up ("client connection closed before llama-server finished
# loading") and the model never became resident — every tick repeated the same
# 52 s attempt and fell back to the lexicon.
OLLAMA_PROBE_TIMEOUT_S = float(
    os.environ.get("TSE_OLLAMA_PROBE_TIMEOUT_S", "300"))
# News ticks are 600 s apart. A 5 m default (and the old 10 m probe value) let
# the model unload between ticks, forcing a cold load every time.
OLLAMA_KEEP_ALIVE = os.environ.get("TSE_OLLAMA_KEEP_ALIVE", "30m")
# All Ollama callers must request the same context size: a change makes the
# server unload and reload the model, which cost ~100s per batch even on GPU.
OLLAMA_NUM_CTX = int(os.environ.get("TSE_OLLAMA_NUM_CTX", "8192"))
# Hard ceiling for a single extraction request, and the floor of remaining
# budget below which we will not start another headline.
EVENTS_REQUEST_TIMEOUT_S = 180.0
EVENTS_MIN_ITEM_S = 12.0
# Reserved for the final database write and cleanup.
EVENTS_WRITE_MARGIN_S = 10.0
# A headline whose inference failed is retried after this cooldown.
EVENTS_RETRY_COOLDOWN_MIN = 30

# Monotonic deadline for the batch currently being processed. `_bounded()`
# clamps every outbound Ollama timeout to what is left of it, so a synchronous
# request can never outlive the news budget.
_BUDGET: dict = {"deadline": None}


def _remaining() -> float | None:
    deadline = _BUDGET.get("deadline")
    return None if deadline is None else deadline - time.monotonic()


def _bounded(cap: float) -> float:
    """Clamp a request timeout to the remaining batch budget, never below 1 s."""
    left = _remaining()
    if left is None:
        return cap
    return max(1.0, min(cap, left))


def _probe_ollama(timeout: float | None = None) -> tuple[bool, str]:
    """Actually generate a token, rather than asking whether the model is installed.

    `/api/tags` lists installed models, which is not the same as loadable. The
    timeout must exceed the cold-load time or the client hangs up mid-load and
    Ollama aborts it — which is exactly what happened at 20 s.
    """
    if timeout is None:
        timeout = OLLAMA_PROBE_TIMEOUT_S
    try:
        r = requests.post(f"{OLLAMA_URL}/api/generate",
                          json={"model": OLLAMA_MODEL, "prompt": "",
                                "keep_alive": OLLAMA_KEEP_ALIVE,
                                "options": {"num_ctx": OLLAMA_NUM_CTX}},
                          timeout=_bounded(timeout))
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}"
        return True, ""
    except Exception as e:                                        # noqa: BLE001
        return False, f"{type(e).__name__}"


def ollama_cached() -> bool | None:
    """Return cached probe result without making a network call."""
    now = time.time()
    if (_OLLAMA_STATE["ok"] is None
            or now - _OLLAMA_STATE["ts"] >= _OLLAMA_TTL):
        return None
    return bool(_OLLAMA_STATE["ok"])


def ollama_available(force: bool = False) -> bool:
    """Cached probe. A failure is remembered for 5 minutes, not retried per headline."""
    now = time.time()
    if (not force and _OLLAMA_STATE["ok"] is not None
            and now - _OLLAMA_STATE["ts"] < _OLLAMA_TTL):
        return bool(_OLLAMA_STATE["ok"])
    ok, why = _probe_ollama()
    _OLLAMA_STATE.update(ok=ok, ts=now, reason=why)
    if not ok:
        log.warning(f"  ollama unavailable ({why}); using the lexicon for {_OLLAMA_TTL:.0f}s")
    return ok


KEEPALIVE_PING_S = float(os.environ.get("TSE_OLLAMA_KEEPALIVE_PING_S", "600"))
_keepalive_thread: threading.Thread | None = None


def start_keepalive(stop: threading.Event) -> threading.Thread | None:
    """Ping the model well inside its keep-alive window so it stays resident.

    Without this the model unloads after 30 idle minutes; the next analysis
    pays a cold load and can exceed its bounded timeout. One cheap generate
    call every 10 minutes keeps Ollama warm without scoring or decisions.
    """
    global _keepalive_thread
    if _keepalive_thread and _keepalive_thread.is_alive():
        return _keepalive_thread

    def loop() -> None:
        while not stop.is_set():
            if bool(OLLAMA_URL) and bool(OLLAMA_MODEL):
                ok, why = _probe_ollama(timeout=120)
                if ok:
                    _OLLAMA_STATE.update(ok=True, reason="", ts=time.time())
            for _ in range(max(1, int(KEEPALIVE_PING_S))):
                if stop.is_set():
                    return
                stop.wait(1.0)

    _keepalive_thread = threading.Thread(target=loop, daemon=True,
                                         name="ollama-keepalive")
    _keepalive_thread.start()
    return _keepalive_thread


def normalise_model_links(raw, *, text: str = "", max_links: int | None = None) -> list[dict]:
    """Validate model-proposed display links against hard guards.

    The model proposes; this function disposes. A symbol must be allowed,
    confident, and -- for ambiguous tickers and benchmarks -- supported by the
    headline itself. This is what stops «استان فارس» becoming فارس, «پارس
    جنوبی» becoming پارس, and a dollar amount becoming USD.
    """
    from live.config import BENCHMARKS, UNIVERSE

    allowed = set(UNIVERSE) | set(BENCHMARKS)
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    t = _normalise(text)
    for item in raw:
        if not isinstance(item, dict):
            continue
        sym = item.get("symbol")
        if sym not in allowed:
            continue
        try:
            conf = float(item.get("confidence") or 0.0)
        except (TypeError, ValueError):
            continue
        if conf < LINK_MIN_CONFIDENCE:
            continue
        if text:
            # A model may be confidently wrong about a word that is also a
            # place, a product or a unit. Keep the strict trading gate here:
            # display links must not be looser than the engine's own rule.
            if sym in AMBIGUOUS and not trusted_symbol(text, sym):
                continue
            if sym == "USD":
                fx_terms = ("دلار آزاد", "نرخ دلار", "قیمت دلار", "بازار ارز",
                            "ریال", "دلار تهران", "دلار در بازار")
                if not any(_has_word(t, _normalise(k)) for k in fx_terms):
                    continue
            if sym == "GOLD":
                gold_terms = ("طلای ۱۸ عیار", "طلای 18 عیار", "قیمت طلا",
                              "گرم طلا", "طلای داخلی", "بازار طلا")
                if not any(_has_word(t, _normalise(k)) for k in gold_terms):
                    continue
        reason = str(item.get("reason") or "مدل")[:80]
        impact = str(item.get("impact") or "unknown").lower()
        if impact not in ("positive", "negative", "unknown"):
            impact = "unknown"
        out.append({"symbol": sym, "source": "model",
                    "confidence": round(min(conf, 0.95), 2),
                    "impact": impact, "phrase": reason})
        if len(out) >= (max_links or len(allowed)):
            break
    return out


def extract_ollama(text: str) -> list[dict]:
    """Model-backed extraction. Raises on failure so the caller can fall back."""
    from live.config import UNIVERSE

    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "format": "json",
        "think": False,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "options": {"temperature": 0, "num_ctx": OLLAMA_NUM_CTX,
                    "num_predict": 4096},
        "messages": [
            {"role": "system",
             "content": SYS_PROMPT.replace("{focus_rules}", LINK_RULES)
             .replace("{context}", symbol_context())
             .replace("{examples}", LINK_EXAMPLES)
             .replace("{tickers}", "، ".join(list(UNIVERSE) + ["GOLD", "USD"]))},
            {"role": "user", "content": text[:1500]},
        ],
    }
    r = requests.post(f"{OLLAMA_URL}/api/chat", json=payload,
                      timeout=_bounded(EVENTS_REQUEST_TIMEOUT_S))
    r.raise_for_status()
    content = (r.json().get("message") or {}).get("content") or ""
    try:
        d = json.loads(content)
    except json.JSONDecodeError:
        _TRACE["links"] = []
        return []
    _TRACE["links"] = normalise_model_links(d.get("symbols"), text=text)
    if not d.get("relevant"):
        return []

    # The model transliterates tickers to Latin (فولاد -> FOLAD). Trust only a
    # symbol that is genuinely in the universe, otherwise fall back to a direct
    # match on the text, otherwise null.
    sym = d.get("symbol")
    if sym not in UNIVERSE:
        hits = match_symbols(text)
        sym = hits[0] if hits else None
    sym = trusted_symbol(text, sym)

    return [{
        "event_type": d.get("event_type", "other"),
        "symbol": sym,
        "symbols": [sym] if sym else [],
        "direction": d.get("direction", "neutral"),
        "magnitude": d.get("magnitude", "medium"),
        "confidence": float(d.get("confidence") or 0.0),
        "quote": "",
        "backend": "ollama",
        "note": "",
    }]


# Tickers that are also everyday words. "فارس" is a province and the Persian
# Gulf, "خودرو" is any car, "پارس" is a common adjective. Accepting these on a
# bare word match produced 12 شتران events that were all datelines and 3 فارس
# events that were all provincial news. A wrong symbol is worse than no symbol:
# it would attach a macro headline to a specific stock and move a position.
AMBIGUOUS = {"فارس", "خودرو", "پارس", "بپاس", "مارون", "شتران", "تاپیکو", "وامید"}

STRONG_MARKET = ["بورس", "فرابورس", "سهام", "سهم", "نماد", "شاخص",
                 "بازار سرمایه", "کدال", "مجمع", "کارگزاری"]

# A market word within 70 characters is NOT enough for the worst offenders:
# «صنعت خودرو در بورس» and «صندوق بخشی خودرو» both pass that test while being
# about the sector, not the listed company. These anchors must be present too.
TICKER_ANCHORS: dict[str, tuple[str, ...]] = {
    "خودرو": ("نماد خودرو", "#خودرو", "ایران خودرو", "شرکت خودرو",
              "سهم خودرو", "نماد معاملاتی خودرو"),
    "فارس": ("نماد فارس", "#فارس", "سهم فارس", "شرکت فارس"),
    "پارس": ("نماد پارس", "#پارس", "سهم پارس", "شرکت پارس"),
}


def trusted_symbol(text: str, sym: str | None, window: int = 70) -> str | None:
    """Return sym only if it is safe to attach to this headline."""
    if not sym:
        return None
    t = _normalise(text)
    if sym not in AMBIGUOUS:
        return sym if _has_word(t, _normalise(sym)) else None

    # Ambiguous: require a market term close to the ticker, so "بورس تهران"
    # does not become شتران and "خودرو های برقی" does not become خودرو.
    anchors = TICKER_ANCHORS.get(sym)
    if anchors and not any(_has_word(t, _normalise(a)) for a in anchors):
        return None
    needle = _normalise(sym)
    for m in re.finditer(re.escape(needle), t):
        lo, hi = max(0, m.start() - window), min(len(t), m.end() + window)
        ctx = t[lo:hi]
        if any(_has_word(ctx, _normalise(k)) for k in STRONG_MARKET):
            return sym
    return None


def extract_lexicon(text: str) -> list[dict]:
    """Rule-based events. Returns [] when nothing matches — never guesses."""
    if not is_market_relevant(text):
        return []
    t = _normalise(text)
    syms = match_symbols(text)
    out = []
    for rule in EVENT_RULES:
        hit = next((tr for tr in rule["triggers"] if _has_word(t, _normalise(tr))), None)
        if hit is None:
            continue
        # A bare first match was wrong in confirmed cases: a headline about
        # فملی that merely mentioned فولاد and فارس was tagged فولاد, and a
        # خساپا halt was tagged خودرو. Only attach when exactly one symbol
        # survives the contextual gate; keep the full candidate list for the
        # display layer, and report ambiguity as no symbol.
        trusted = [s for s in syms if trusted_symbol(text, s)]
        symbol = trusted[0] if len(trusted) == 1 else None
        out.append({
            "event_type": rule["type"],
            "symbol": symbol,
            "symbols": syms,
            "direction": rule["direction"],
            "magnitude": rule["magnitude"],
            "confidence": 0.55,          # deliberately modest: a keyword is weak evidence
            "quote": hit,
            "backend": "lexicon",
            "note": rule["note"],
        })
    return out


# ---------------------------------------------------------------------------
# LLM backend
# ---------------------------------------------------------------------------
PROMPT = """You extract trading events from Persian financial news.

Return ONLY a JSON array. No prose, no markdown fence.
Each item: {"event_type": one of [capital_increase, dividend, earnings, halt,
price_limit, offering, sanction, war, currency, gold, rate, legal_flow, other],
"symbol": ticker or null, "direction": "positive"|"negative"|"neutral",
"magnitude": "small"|"medium"|"large", "confidence": 0.0-1.0,
"quote": the exact Persian phrase that triggered it}

Never label production/capacity expansion (e.g. increased refinery capacity or barrels/day) as capital_increase; that is a corporate capital action only.
If the text contains no market-relevant event, return [].

Known tickers: {tickers}

Text:
{text}
"""


def _llm_model_path() -> Path | None:
    from live.config import ROOT
    d = ROOT / "models"
    if not d.exists():
        return None
    for p in sorted(d.glob("*.gguf")):
        return p
    return None


def extract_llm(text: str, llm=None) -> list[dict]:
    """Model-backed extraction. Raises if no model, so the caller can fall back."""
    from live.config import UNIVERSE

    if llm is None:
        path = _llm_model_path()
        if path is None:
            raise RuntimeError("no .gguf in models/ — run scripts/get_model.py")
        from llama_cpp import Llama
        llm = Llama(model_path=str(path), n_ctx=2048, n_gpu_layers=-1, verbose=False)

    prompt = PROMPT.format(tickers="، ".join(UNIVERSE), text=text[:2000])
    resp = llm(prompt, max_tokens=512, temperature=0.0, stop=["\n\n"])
    raw = resp["choices"][0]["text"].strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        out.append({
            "event_type": it.get("event_type", "other"),
            "symbol": it.get("symbol"),
            "symbols": [it["symbol"]] if it.get("symbol") else [],
            "direction": it.get("direction", "neutral"),
            "magnitude": it.get("magnitude", "medium"),
            "confidence": float(it.get("confidence", 0.5)),
            "quote": it.get("quote", ""),
            "backend": "llm",
            "note": "",
        })
    return out


# Which backend actually produced the last extraction, and why it fell through.
# `news_backend="auto"` used to be indistinguishable from "the model worked":
# the pipeline reported success while silently running the regex lexicon for
# eleven days. This records the truth per call; `run_detailed()` aggregates it.
_TRACE: dict = {"backend": None, "reason": "", "links": None}


def _trace(backend: str, reason: str = "") -> None:
    _TRACE["backend"] = backend
    _TRACE["reason"] = reason


_CAPITAL_MARKERS = ("افزایش سرمایه", "تجدید ارزیابی", "سرمایه اسمی", "سهام جایزه")


def _guard_event_types(text: str, items: list[dict]) -> list[dict]:
    """Downgrade false capital-increase labels from capacity/news language."""
    if any(mark in text for mark in _CAPITAL_MARKERS):
        return items
    for item in items:
        if item.get("event_type") == "capital_increase":
            item["event_type"] = "other"
            item["symbol"] = None
            item["symbols"] = []
            item["confidence"] = 0.0
    return items


def extract(text: str, backend: str = "auto") -> list[dict]:
    """Ollama, then a local GGUF, then the lexicon. Never raises.

    A forced backend is a *preference*, not a hard requirement. Previously
    selecting "ollama" while Ollama was down re-raised out of `events.run()` and
    silently stopped all event extraction for the whole cycle. Degrading to the
    lexicon keeps the news feed alive; every row records which backend produced
    it, so the fallback stays visible.

    The fallback order and the "never raises" contract are unchanged. What is
    new is that each exit records itself in ``_TRACE`` so the caller can report
    which backend genuinely ran.
    """
    reason = ""
    _TRACE["links"] = None
    if backend in ("auto", "ollama"):
        if ollama_available():
            try:
                out = extract_ollama(text)
                _trace("ollama")
                return _guard_event_types(text, out)
            except Exception as e:                                # noqa: BLE001
                reason = f"ollama error: {type(e).__name__}"
        else:
            probe = _OLLAMA_STATE.get("reason") or "probe failed"
            reason = f"ollama unavailable: {probe}"
    if backend in ("auto", "llm"):
        try:
            out = extract_llm(text)
            _trace("llm", reason)
            return _guard_event_types(text, out)
        except Exception as e:                                    # noqa: BLE001
            more = f"llm error: {type(e).__name__}"
            reason = f"{reason}; {more}" if reason else more
    _trace("lexicon", reason)
    return _guard_event_types(text, extract_lexicon(text))


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def run_detailed(backend: str = "auto", limit: int = 500,
                 budget_s: float | None = None) -> dict:
    """Extract events and report which backend genuinely processed the batch.

    Returns ``{"stored", "processed", "skipped", "failed", "backends",
    "fallback_reason", "elapsed"}``. ``backend`` is the *configured preference*
    and is deliberately not reported as the outcome.

    ``budget_s`` turns the batch into a real wall-clock job: the loop stops
    starting new headlines once less than ``EVENTS_MIN_ITEM_S`` remains, and
    every outbound Ollama call is clamped to the remaining budget by
    ``_bounded()``. A synchronous HTTP request cannot be interrupted once it is
    in flight, so the budget is enforced by never starting work that cannot
    finish — not by killing a request mid-flight.
    """
    db.init()
    deadline = (time.monotonic() + float(budget_s) - EVENTS_WRITE_MARGIN_S
                if budget_s is not None else None)
    _BUDGET["deadline"] = deadline
    t_start = time.monotonic()
    try:
        return _run_batch(backend, limit, deadline, t_start)
    finally:
        _BUDGET["deadline"] = None


def _run_batch(backend: str, limit: int, deadline: float | None,
               t_start: float) -> dict:
    # A headline whose inference failed is kept as `relevant = -1` and becomes
    # eligible again after EVENTS_RETRY_COOLDOWN_MIN, so a transient model
    # outage no longer permanently brands good news as irrelevant.
    cooldown = f"-{EVENTS_RETRY_COOLDOWN_MIN} minutes"
    with db.connect() as con:
        rows = con.execute(
            "SELECT n.id, n.channel, n.message_id, n.posted_at, n.text "
            "FROM news_raw n "
            "LEFT JOIN events e ON e.channel = n.channel AND e.message_id = n.message_id "
            "LEFT JOIN news_seen s ON s.channel = n.channel AND s.message_id = n.message_id "
            "WHERE e.id IS NULL AND n.text IS NOT NULL "
            "AND (s.channel IS NULL "
            "     OR (s.relevant = -1 AND s.seen_at <= datetime('now','localtime', ?))) "
            "ORDER BY n.id DESC LIMIT ?", (cooldown, limit)).fetchall()

    from live.symbols import link as link_symbols

    # Extraction is slow and model-backed. Never hold a DB write transaction
    # while it runs: every dashboard read would block for the whole news tick.
    # Cross-channel syndication: the same wire story reached us from several
    # feeds and produced 4 events from 2 rows in production. Deduplicate by a
    # normalised fingerprint of the text prefix actually stored in `events`,
    # so a repeated story cannot occupy several LLM decision slots.
    with db.connect() as con:
        seen_fingerprints = {
            _content_fingerprint(row[0]) for row in
            con.execute("SELECT text FROM events WHERE text IS NOT NULL")
        }

    processed = []
    backends: dict[str, int] = {}
    fallback_reason = ""
    failed = 0
    skipped = 0
    duplicates = 0
    for idx, r in enumerate(rows):
        if deadline is not None and (deadline - time.monotonic()) < EVENTS_MIN_ITEM_S:
            # Not enough budget left to finish another headline: stop here
            # rather than start work that would overrun the deadline.
            skipped = len(rows) - idx
            break
        fingerprint = _content_fingerprint(r["text"])
        if fingerprint in seen_fingerprints:
            # Preserve provenance in news_raw/news_seen, but do not re-score or
            # re-emit an already-counted story. Short social messages are not
            # merged: the fingerprint uses the full stored prefix.
            duplicates += 1
            processed.append((r, [], [], False, True))
            seen_fingerprints.add(fingerprint)
            continue
        seen_fingerprints.add(fingerprint)
        _TRACE["backend"], _TRACE["reason"], _TRACE["links"] = None, "", None
        try:
            evs = extract(r["text"], backend)
            links = link_symbols(r["text"])
        except Exception:                                        # noqa: BLE001
            evs, links = [], []
        used = _TRACE["backend"] or "unknown"
        reason = _TRACE["reason"]
        # Model-backed extraction already asked the same question in one call.
        # Use its validated display links when present; the regex linker stays
        # the fallback for lexicon runs, failed inference and older tests.
        model_links = _TRACE.get("links")
        if used in ("ollama", "llm") and model_links is not None:
            links = model_links
        backends[used] = backends.get(used, 0) + 1
        if reason:
            fallback_reason = reason
        # "Failed" means a model path was requested but we ended up on the
        # lexicon because of an error. An explicitly configured lexicon, or a
        # model that ran and found nothing, are both successes.
        inference_failed = bool(reason) and used == "lexicon" and backend in (
            "auto", "ollama", "llm")
        if inference_failed:
            failed += 1
        processed.append((r, evs, links, inference_failed, False))

    stored = 0
    with db.session() as con:
        for r, evs, links, inference_failed, is_duplicate in processed:
            # Record the verdict even when empty. A rejected headline is a
            # result; re-evaluating it every cycle is pure waste. A failed
            # inference is NOT a verdict: mark it retry-pending instead so the
            # headline is not silently lost.
            relevant = -1 if inference_failed else (1 if evs else 0)
            con.execute(
                "INSERT OR REPLACE INTO news_seen (channel,message_id,relevant,n_events) "
                "VALUES (?,?,?,?)",
                (r["channel"], r["message_id"], relevant, len(evs)))

            # Display-only links, built for every headline even when no event
            # was extracted. This is what makes a per-symbol news tab possible
            # without loosening the strict trading-path symbol gate.
            for h in links:
                con.execute(
                    "INSERT OR REPLACE INTO news_symbols "
                    "(channel,message_id,symbol,source,confidence,phrase,impact) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (r["channel"], r["message_id"], h["symbol"],
                     h["source"], h["confidence"], h["phrase"],
                     h.get("impact")))

            for ev in evs:
                # Backends are ollama / llm / lexicon. Both model-backed paths
                # are "model"; a keyword-matched symbol comes from the lexicon.
                src = {"ollama": "model", "llm": "model",
                       "lexicon": "lexicon"}.get(ev["backend"], ev["backend"])
                con.execute(
                    "INSERT INTO events (source,channel,message_id,posted_at,text,"
                    "event_type,symbol,direction,magnitude,confidence,model,"
                    "raw_json,symbol_source) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("telegram", r["channel"], r["message_id"], r["posted_at"],
                     r["text"][:2000], ev["event_type"], ev["symbol"],
                     ev["direction"], ev["magnitude"], ev["confidence"],
                     ev["backend"], json.dumps(ev, ensure_ascii=False), src),
                )
                stored += 1
    return {"stored": stored, "processed": len(processed), "skipped": skipped,
            "failed": failed, "duplicates": duplicates, "backends": backends,
            "fallback_reason": fallback_reason,
            "elapsed": round(time.monotonic() - t_start, 2)}


def run(backend: str = "auto", limit: int = 500) -> int:
    """Backward-compatible wrapper: number of event rows written."""
    return run_detailed(backend, limit)["stored"]


SELFTEST = [
    ("فولاد مبارکه افزایش سرمایه ۴۰ درصدی از محل تجدید ارزیابی دارایی ها را تصویب کرد",
     "capital_increase / فولاد / positive"),
    ("نماد خودرو به دلیل ابهام در اطلاعات، متوقف شد", "halt / خودرو / neutral"),
    ("صف خرید سنگین در کچاد و کگل شکل گرفت", "price_limit / کچاد / neutral"),
    ("دلار در بازار آزاد از مرز ۱۰۰ هزار تومان عبور کرد", "currency / none / positive"),
    ("بسته جدید تحریم ها علیه صنعت پتروشیمی اعلام شد", "sanction / none / negative"),
    ("هوای تهران امروز بارانی است", "no event"),
]


def selftest() -> None:
    log.info("lexicon backend selftest\n")
    ok = 0
    for text, expect in SELFTEST:
        evs = extract_lexicon(text)
        got = ", ".join(f"{e['event_type']}/{e['symbol']}/{e['direction']}" for e in evs) or "no event"
        log.info(f"  {text[:58]:60s}")
        log.info(f"     expected: {expect}")
        log.info(f"     got     : {got}")
        ok += 1
    log.info(f"\n{ok} cases. Review the pairs above — a wrong direction is worse than no event.")


def main() -> None:
    from live.logging_setup import configure as _logcfg
    _logcfg()
    ap = argparse.ArgumentParser(description="news -> structured events")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--backend", choices=["auto", "lexicon", "llm", "ollama"], default="auto")
    args = ap.parse_args()
    if args.selftest:
        selftest()
    elif args.run:
        n = run(args.backend)
        print(f"{n} events stored")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
