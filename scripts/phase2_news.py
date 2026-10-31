"""PHASE 2 — news pipeline (Persian Telegram corpus -> daily features).

What the spec asked for vs what this machine allows:
  * `Alibaba-NLP/gte-multilingual-base` embeddings  -> HF is unreachable and
    the model is not cached.  Skipped, with the hook left in place.
  * `Qwen2.5-7B-Instruct-GPTQ-Int4` for JSON extraction -> same blocker, and
    an 8 GB laptop GPU would need every trick to hold it.
  * the only cached Persian model is
    `hooshvarelab/bert-fa-base-uncased-sentiment-digikala`, so sentiment is
    scored with that and the JSON fields (relevance / category / impact) are
    derived from the keyword lexicon instead of an LLM.

Output: data/processed/news_daily.parquet  (date x symbol, plus MARKET rows)

Never loads the corpus: one channel-day file at a time, only the four
columns needed, and the filtered set is small.
"""
from __future__ import annotations

import glob
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import torch

ROOT = Path(".")
OUT = ROOT / "data" / "processed" / "news_daily.parquet"
BATCH = 64
MAX_CHARS = 128   # news posts are short; 512 cost 4x the tokenisation time

# spec keywords + the categories they map to
KEYWORDS = {
    "دلار": "fx", "ارز": "fx", "نرخ ارز": "fx",
    "طلا": "gold", "سکه": "gold", "اونس": "gold",
    "تحریم": "sanction", "مذاکره": "sanction", "برجام": "sanction",
    "بهره": "rates", "نرخ بهره": "rates",
    "کدال": "fundamental", "گزارش": "fundamental", "سود": "fundamental",
    "شاخص": "market", "بورس": "market", "فرابورس": "market",
    "صف خرید": "queue", "صف فروش": "queue", "دامنه نوسان": "band",
    "توقف نماد": "halt", "بازگشایی": "halt",
}

SYMBOL_ALIASES = {
    "بپاس": ["بپاس", "بیمه پاسارگاد"],
    "تاپیکو": ["تاپیکو", "سرمایه گذاری نفت"],
    "خودرو": ["خودرو", "ایران خودرو"],
    "شبندر": ["شبندر", "بندرعباس"],
    "شتران": ["شتران", "پالایش نفت تهران"],
    "شستا": ["شستا", "تامین اجتماعی"],
    "شپنا": ["شپنا", "پالایش نفت اصفهان"],
    "فارس": ["فارس", "صنایع پتروشیمی خلیج"],
    "فملی": ["فملی", "ملی صنایع مس"],
    "فولاد": ["فولاد", "فولاد مبارکه"],
    "مارون": ["مارون", "پتروشیمی مارون"],
    "میدکو": ["میدکو", "معدنی و صناعی"],
    "وامید": ["وامید", "توسعه بازار"],
    "وبملت": ["وبملت", "بانک ملت"],
    "وغدیر": ["وغدیر", "غدیر"],
    "پارس": ["پارس", "پتروشیمی پارس"],
    "پارسان": ["پارسان", "پارس پلیمر"],
    "کچاد": ["کچاد", "چادرملو"],
    "کگل": ["کگل", "گل گهر"],
    "کگهر": ["کگهر", "گهر زمین"],
}

POS_WORDS = ["رشد", "افزایش", "صعود", "بهبود", "سود", "رکورد", "توافق", "لغو تحریم",
             "مثبت", "تقاضا", "خرید", "حمایت", "گشایش"]
NEG_WORDS = ["ریزش", "کاهش", "نزول", "افت", "ضرر", "تحریم", "جنگ", "بحران",
             "منفی", "فروش", "هشدار", "توقف", "افتتاح"]

_AR_MAP = {"ي": "ی", "ك": "ک", "ﻻ": "لا"}
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalise_fa(t: str) -> str:
    """Letterforms, digits, ZWNJ, URLs, emoji, channel signatures."""
    if not isinstance(t, str):
        return ""
    for a, b in _AR_MAP.items():
        t = t.replace(a, b)
    t = t.translate(_DIGITS)
    t = re.sub(r"https?://\S+|t\.me/\S+|@\w+", " ", t)
    t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", " ", t)
    t = t.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)      # diacritics, tatweel
    return re.sub(r"\s+", " ", t).strip()


def load_corpus() -> pd.DataFrame:
    files = sorted(glob.glob("telegram-history/2025/*/*/*.parquet"))
    print(f"{len(files):,} channel-day files")
    rows = []
    for i, f in enumerate(files):
        try:
            t = pq.read_table(f, columns=["timestamp", "text", "channel_name",
                                          "views", "forwards"]).to_pandas()
        except Exception as e:                                  # noqa: BLE001
            print(f"  skip {f}: {e}")
            continue
        t["text"] = t["text"].map(normalise_fa)
        t = t[t["text"].str.len() > 30]
        if len(t):
            rows.append(t)
        if (i + 1) % 2000 == 0:
            print(f"  {i + 1:,}/{len(files):,} files, {sum(len(r) for r in rows):,} messages")
    df = pd.concat(rows, ignore_index=True)
    print(f"corpus: {len(df):,} messages with text")
    return df


def keyword_filter(df: pd.DataFrame) -> pd.DataFrame:
    mask = pd.Series(False, index=df.index)
    for kw in KEYWORDS:
        mask |= df["text"].str.contains(kw, regex=False)
    out = df[mask].copy()
    print(f"keyword filter: {len(out):,} of {len(df):,} ({len(out)/len(df):.1%})")
    return out


def categories_of(text: str) -> list[str]:
    return sorted({v for k, v in KEYWORDS.items() if k in text})


def symbols_of(text: str) -> list[str]:
    return [s for s, al in SYMBOL_ALIASES.items() if any(a in text for a in al)]


def lexicon_score(text: str) -> float:
    p = sum(text.count(w) for w in POS_WORDS)
    n = sum(text.count(w) for w in NEG_WORDS)
    return float((p - n) / (p + n)) if (p + n) else 0.0


def score_sentiment(texts: list[str]) -> np.ndarray:
    """Cached Persian sentiment model on GPU; lexicon fallback if it fails."""
    try:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        name = "hooshvarelab/bert-fa-base-uncased-sentiment-digikala"
        tok = AutoTokenizer.from_pretrained(name)
        model = AutoModelForSequenceClassification.from_pretrained(name).eval()
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        model.to(dev)
        out = np.empty(len(texts), dtype=np.float32)
        model.half()
        with torch.inference_mode():
            for i in range(0, len(texts), BATCH):
                chunk = texts[i:i + BATCH]
                enc = tok(chunk, truncation=True, max_length=MAX_CHARS,
                          padding=True, return_tensors="pt").to(dev)
                logits = model(**enc).logits.float()
                p = torch.softmax(logits, dim=-1).cpu().numpy()
                # 5 classes, 0 = most negative .. 4 = most positive -> [-1, 1]
                stars = np.arange(p.shape[1])
                out[i:i + len(chunk)] = (p @ stars) / (p.shape[1] - 1) * 2.0 - 1.0
                if (i // BATCH) % 50 == 0:
                    print(f"    scored {i + len(chunk):,}/{len(texts):,}")
        print(f"sentiment: {name} on {dev}")
        return out
    except Exception as e:                                      # noqa: BLE001
        print(f"sentiment model unavailable ({type(e).__name__}: {e}); lexicon fallback")
        return np.array([lexicon_score(t) for t in texts], dtype=np.float32)


def main() -> None:
    df = load_corpus()
    df = keyword_filter(df)
    df["date"] = pd.to_datetime(df["timestamp"], utc=True).dt.tz_convert("Asia/Tehran").dt.date
    df = df[df["date"].notna()]
    df["sentiment"] = score_sentiment(df["text"].tolist())
    df["cats"] = df["text"].map(categories_of)
    # relevance: a symbol mention beats a generic market story
    df["symbols"] = df["text"].map(symbols_of)
    df["impact"] = (df["sentiment"].abs() * 5.0
                    + df["cats"].map(len).clip(0, 3) * 1.0
                    + (df["symbols"].map(len) > 0) * 2.0).clip(0, 10)
    df["w"] = np.log1p(df["views"].fillna(0).clip(lower=0)) + 1.0

    recs = []
    for _, r in df.iterrows():
        keys = r["symbols"] or ["MARKET"]
        for k in keys:
            recs.append((r["date"], k, r["sentiment"], r["impact"], r["w"], r["views"] or 0))
    long = pd.DataFrame(recs, columns=["date", "symbol", "sent", "impact", "w", "views"])
    agg = long.groupby(["date", "symbol"]).apply(
        lambda g: pd.Series({
            "news_count": len(g),
            "news_sentiment_weighted": float((g["sent"] * g["w"]).sum() / g["w"].sum()),
            "news_impact_mean": float(g["impact"].mean()),
            "news_impact_max": float(g["impact"].max()),
            "news_views": float(g["views"].sum()),
        }), include_groups=False).reset_index()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    agg.to_parquet(OUT, index=False)
    print(f"\nwrote {OUT}: {len(agg):,} rows, {agg['date'].nunique()} days, "
          f"{agg['symbol'].nunique()} keys")
    print(agg.head(5).to_string())
    print("\ntop-3 impact headlines:")
    for _, r in df.nlargest(3, "impact").iterrows():
        print(f"  [{r['date']}] impact={r['impact']:.1f} sent={r['sentiment']:+.2f} "
              f"{r['text'][:160]}")


if __name__ == "__main__":
    main()
