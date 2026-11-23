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
import time
from pathlib import Path

import requests

from live import db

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
    t = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    t = re.sub(r"[إأٱآ]", "ا", t)
    return re.sub(r"\s+", " ", t).lower()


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

SYS_PROMPT = """تحلیل‌گر بازار سرمایه ایران هستی. فقط JSON بده، بدون توضیح.

معیار «مرتبط» بودن را دقیق رعایت کن:
مرتبط است اگر خبر بتواند قیمت سهام یا شاخص را جابه‌جا کند:
- هر خبر مستقیم دربارهٔ بورس، سهام، نماد، شاخص، صندوق، عرضه، کدال
- هر خبر کلان اقتصادی: ارز، دلار، طلا، تورم، نرخ بهره، بودجه، نفت، پتروشیمی
- هر خبر امنیتی و سیاسی که ریسک کل بازار را عوض می‌کند: جنگ، حمله، رزمایش،
  تحریم، تنش منطقه‌ای، هشدار امنیتی، مذاکرات هسته‌ای
  (این‌ها مرتبط‌اند چون ریسک کل بازار و نرخ ارز را حرکت می‌دهند)

نامرتبط است اگر صرفاً اداری، رفاهی، ورزشی، فرهنگی یا تشریفاتی است:
- پرداخت مطالبات، وام کشاورزان، طرح‌های عمرانی محلی
- دیدار و سفر تشریفاتی، گفت‌وگوی تلفنی دیپلماتیک بدون نتیجهٔ اقتصادی
- حوادث، جنایت، ورزش، هوا

اگر خبر به بازار سرمایه ایران مربوط نیست:
{"relevant": false}

اگر مربوط است:
{"relevant": true, "event_type": "...", "symbol": null, "direction": "...", "confidence": 0.0}

event_type یکی از: capital_increase, dividend, earnings, halt, price_limit,
offering, sanction, war, currency, gold, rate, legal_flow, market_move, other
direction یکی از: positive, negative, neutral

قاعده مهم برای symbol: فقط یکی از این نمادهای فارسی را برگردان، دقیقاً همان‌طور که نوشته شده:
{tickers}
اگر خبر به هیچ‌کدام مربوط نیست، symbol را null بگذار. هرگز نماد را به لاتین ننویس."""


_OLLAMA_TTL = 300.0
_OLLAMA_STATE: dict = {"ok": None, "ts": 0.0, "reason": ""}


def _probe_ollama(timeout: float = 20.0) -> tuple[bool, str]:
    """Actually generate a token, rather than asking whether the model is installed.

    `/api/tags` lists installed models, which is not the same as loadable. On this
    machine `qwen3.5:4b` is installed but cannot fit in VRAM alongside another
    resident model (5.8 of 8.2 GB already used), so every request paid a 120 s
    timeout before falling back. Probing with a real empty generate surfaces that
    in ~20 s instead of two minutes per headline.
    """
    try:
        r = requests.post(f"{OLLAMA_URL}/api/generate",
                          json={"model": OLLAMA_MODEL, "prompt": "",
                                "keep_alive": "10m"},
                          timeout=timeout)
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
        print(f"  ollama unavailable ({why}); using the lexicon for {_OLLAMA_TTL:.0f}s")
    return ok


def extract_ollama(text: str) -> list[dict]:
    """Model-backed extraction. Raises on failure so the caller can fall back."""
    from live.config import UNIVERSE

    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0, "num_predict": 160},
        "messages": [
            {"role": "system",
             "content": SYS_PROMPT.replace("{tickers}", "، ".join(UNIVERSE))},
            {"role": "user", "content": text[:1500]},
        ],
    }
    r = requests.post(f"{OLLAMA_URL}/api/chat", json=payload, timeout=30)
    r.raise_for_status()
    content = (r.json().get("message") or {}).get("content") or ""
    try:
        d = json.loads(content)
    except json.JSONDecodeError:
        return []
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


def trusted_symbol(text: str, sym: str | None, window: int = 70) -> str | None:
    """Return sym only if it is safe to attach to this headline."""
    if not sym:
        return None
    t = _normalise(text)
    if sym not in AMBIGUOUS:
        return sym if _has_word(t, _normalise(sym)) else None

    # Ambiguous: require a market term close to the ticker, so "بورس تهران"
    # does not become شتران and "خودروهای برقی" does not become خودرو.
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
        first = trusted_symbol(text, syms[0]) if syms else None
        out.append({
            "event_type": rule["type"],
            "symbol": first,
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


def extract(text: str, backend: str = "auto") -> list[dict]:
    """Ollama, then a local GGUF, then the lexicon. Never raises.

    A forced backend is a *preference*, not a hard requirement. Previously
    selecting "ollama" while Ollama was down re-raised out of `events.run()` and
    silently stopped all event extraction for the whole cycle. Degrading to the
    lexicon keeps the news feed alive; every row records which backend produced
    it, so the fallback stays visible.
    """
    if backend in ("auto", "ollama") and ollama_available():
        try:
            return extract_ollama(text)
        except Exception:                                        # noqa: BLE001, S110
            pass
    if backend in ("auto", "llm"):
        try:
            return extract_llm(text)
        except Exception:                                        # noqa: BLE001, S110
            pass
    return extract_lexicon(text)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def run(backend: str = "auto", limit: int = 500) -> int:
    """Extract events from news_raw rows that have none yet."""
    db.init()
    with db.connect() as con:
        rows = con.execute(
            "SELECT n.id, n.channel, n.message_id, n.posted_at, n.text "
            "FROM news_raw n "
            "LEFT JOIN events e ON e.channel = n.channel AND e.message_id = n.message_id "
            "LEFT JOIN news_seen s ON s.channel = n.channel AND s.message_id = n.message_id "
            "WHERE e.id IS NULL AND s.channel IS NULL AND n.text IS NOT NULL "
            "ORDER BY n.id DESC LIMIT ?", (limit,)).fetchall()

    from live.symbols import link as link_symbols

    # Extraction is slow and model-backed. Never hold a DB write transaction
    # while it runs: every dashboard read would block for the whole news tick.
    processed = []
    for r in rows:
        try:
            evs = extract(r["text"], backend)
            links = link_symbols(r["text"])
        except Exception:                                        # noqa: BLE001
            evs, links = [], []
        processed.append((r, evs, links))

    stored = 0
    with db.session() as con:
        for r, evs, links in processed:
            # Record the verdict even when empty. A rejected headline is a
            # result; re-evaluating it every cycle is pure waste.
            con.execute(
                "INSERT OR REPLACE INTO news_seen (channel,message_id,relevant,n_events) "
                "VALUES (?,?,?,?)",
                (r["channel"], r["message_id"], 1 if evs else 0, len(evs)))

            # Display-only links, built for every headline even when no event
            # was extracted. This is what makes a per-symbol news tab possible
            # without loosening the strict trading-path symbol gate.
            for h in links:
                con.execute(
                    "INSERT OR REPLACE INTO news_symbols "
                    "(channel,message_id,symbol,source,confidence,phrase) "
                    "VALUES (?,?,?,?,?,?)",
                    (r["channel"], r["message_id"], h["symbol"],
                     h["source"], h["confidence"], h["phrase"]))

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
                     r["text"][:500], ev["event_type"], ev["symbol"],
                     ev["direction"], ev["magnitude"], ev["confidence"],
                     ev["backend"], json.dumps(ev, ensure_ascii=False), src),
                )
                stored += 1
    return stored


SELFTEST = [
    ("فولاد مبارکه افزایش سرمایه ۴۰ درصدی از محل تجدید ارزیابی دارایی‌ها را تصویب کرد",
     "capital_increase / فولاد / positive"),
    ("نماد خودرو به دلیل ابهام در اطلاعات، متوقف شد", "halt / خودرو / neutral"),
    ("صف خرید سنگین در کچاد و کگل شکل گرفت", "price_limit / کچاد / neutral"),
    ("دلار در بازار آزاد از مرز ۱۰۰ هزار تومان عبور کرد", "currency / none / positive"),
    ("بسته جدید تحریم‌ها علیه صنعت پتروشیمی اعلام شد", "sanction / none / negative"),
    ("هوای تهران امروز بارانی است", "no event"),
]


def selftest() -> None:
    print("lexicon backend selftest\n")
    ok = 0
    for text, expect in SELFTEST:
        evs = extract_lexicon(text)
        got = ", ".join(f"{e['event_type']}/{e['symbol']}/{e['direction']}" for e in evs) or "no event"
        print(f"  {text[:58]:60s}")
        print(f"     expected: {expect}")
        print(f"     got     : {got}")
        ok += 1
    print(f"\n{ok} cases. Review the pairs above — a wrong direction is worse than no event.")


def main() -> None:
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
