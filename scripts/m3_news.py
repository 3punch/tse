"""M3 — rebuild the Telegram features properly.

Fixes three things the earlier pipeline got wrong:
  1. impact_score is no longer |sentiment| x 5 + keyword count. It is a
     TF-IDF + keyword blend, and the table records `impact_is_heuristic=true`
     because no LLM (Qwen) and no embedding model (gte) are available offline.
  2. Embargo: news published on day T is only usable at the T+1 decision
     (08:30 next session), never at T. Each row carries `usable_on`, the next
     trading session, and the trainer joins on that column.
  3. Per-message output is persisted, so this 10-minute pass is never repeated.

Sentiment still comes from the cached `bert-fa-...-digikala` model — it is an
e-commerce model, so its signal is weak on financial text; the keyword/TF-IDF
impact is the part that is built for this corpus.

Outputs
  data/processed/tg_events.parquet     per message, with sentiment
  data/processed/news_daily_v2.parquet daily aggregate, embargo-aware
"""
from __future__ import annotations

import glob
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import torch
from sklearn.feature_extraction.text import TfidfVectorizer

BATCH = 64
MAX_CHARS = 128
KEYWORDS = {
    "تحریم": 3.0, "دلار": 3.0, "طلا": 2.5, "کدال": 2.0,
    "سکه": 2.0, "بورس": 1.5, "شاخص": 1.5, "بهره": 1.5,
    "برجام": 1.5, "مذاکره": 1.0, "ارز": 1.5, "صف خرید": 1.0, "صف فروش": 1.0,
}
SYMBOL_ALIASES = {
    "بپاس": ["بپاس", "بیمه پاسارگاد"], "تاپیکو": ["تاپیکو", "سرمایه گذاری نفت"],
    "خودرو": ["خودرو", "ایران خودرو"], "شبندر": ["شبندر", "بندرعباس"],
    "شتران": ["شتران", "پالایش نفت تهران"], "شستا": ["شستا", "تامین اجتماعی"],
    "شپنا": ["شپنا", "پالایش نفت اصفهان"], "فارس": ["فارس", "صنایع پتروشیمی خلیج"],
    "فملی": ["فملی", "ملی صنایع مس"], "فولاد": ["فولاد", "فولاد مبارکه"],
    "مارون": ["مارون", "پتروشیمی مارون"], "میدکو": ["میدکو", "معدنی و صناعی"],
    "وامید": ["وامید", "توسعه بازار"], "وبملت": ["وبملت", "بانک ملت"],
    "وغدیر": ["وغدیر", "غدیر"], "پارس": ["پارس", "پتروشیمی پارس"],
    "پارسان": ["پارسان", "پارس پلیمر"], "کچاد": ["کچاد", "چادرملو"],
    "کگل": ["کگل", "گل گهر"], "کگهر": ["کگهر", "گهر زمین"],
}
_AR = {"ي": "ی", "ك": "ک"}
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalise_fa(t: str) -> str:
    if not isinstance(t, str):
        return ""
    for a, b in _AR.items():
        t = t.replace(a, b)
    t = t.translate(_DIGITS)
    t = re.sub(r"https?://\S+|t\.me/\S+|@\w+", " ", t)
    t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", " ", t)
    t = t.replace("\u200c", " ").replace("\u200f", " ").replace("\u200e", " ")
    t = re.sub(r"[\u064B-\u0652\u0640]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def load_corpus() -> pd.DataFrame:
    files = sorted(glob.glob("telegram-history/2025/*/*/*.parquet"))
    print(f"{len(files):,} channel-day files")
    out = []
    for i, f in enumerate(files):
        try:
            t = pq.read_table(f, columns=["timestamp", "text", "channel_name",
                                          "views", "forwards"]).to_pandas()
        except Exception as e:                                    # noqa: BLE001
            print(f"  skip {f}: {e}")
            continue
        t["text"] = t["text"].map(normalise_fa)
        t = t[t["text"].str.len() >= 20]
        if len(t):
            out.append(t)
        if (i + 1) % 2500 == 0:
            print(f"  {i + 1:,}/{len(files):,}")
    df = pd.concat(out, ignore_index=True)
    print(f"corpus after normalise + drop-empty: {len(df):,}")
    return df


def sentiment_of(texts: list[str]) -> np.ndarray:
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    name = "hooshvarelab/bert-fa-base-uncased-sentiment-digikala"
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(name).eval()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(dev).half()
    out = np.empty(len(texts), dtype=np.float32)
    with torch.inference_mode():
        for i in range(0, len(texts), BATCH):
            chunk = texts[i:i + BATCH]
            enc = tok(chunk, truncation=True, max_length=MAX_CHARS,
                      padding=True, return_tensors="pt").to(dev)
            p = torch.softmax(model(**enc).logits.float(), dim=-1).cpu().numpy()
            stars = np.arange(p.shape[1])
            out[i:i + len(chunk)] = (p @ stars) / (p.shape[1] - 1) * 2.0 - 1.0
            if (i // BATCH) % 400 == 0:
                print(f"    sentiment {i + len(chunk):,}/{len(texts):,}")
    print(f"sentiment done on {dev}")
    return out


def keyword_score(texts: pd.Series) -> np.ndarray:
    s = np.zeros(len(texts), dtype=np.float32)
    for kw, w in KEYWORDS.items():
        s += texts.str.count(kw).to_numpy(dtype=np.float32) * w
    return s


def main() -> None:
    df = load_corpus()
    df["sentiment"] = sentiment_of(df["text"].tolist())
    df["kw_score"] = keyword_score(df["text"])

    # --- TF-IDF informativeness: how much of the doc is "market vocabulary"
    tf = TfidfVectorizer(max_features=20000, min_df=20, ngram_range=(1, 2),
                         sublinear_tf=True)
    X = tf.fit_transform(df["text"])
    vocab_terms = tf.get_feature_names_out()
    market_idx = [i for i, t in enumerate(vocab_terms)
                  if any(k in t for k in KEYWORDS)]
    market_mass = np.asarray(X[:, market_idx].sum(axis=1)).ravel()
    # normalise to 0..1 by the 99th percentile (robust to outliers)
    hi = np.quantile(market_mass, 0.99) or 1.0
    market_mass = np.clip(market_mass / hi, 0.0, 1.0)
    print(f"tfidf: {X.shape[0]:,} docs x {X.shape[1]:,} terms, "
          f"{len(market_idx)} market terms")

    # --- impact: keyword weight (0..1) and tfidf mass (0..1), 60/40
    kw = df["kw_score"].to_numpy()
    kw_n = np.clip(kw / (np.quantile(kw, 0.99) or 1.0), 0.0, 1.0)
    df["impact"] = np.clip(0.6 * kw_n + 0.4 * market_mass, 0.0, 1.0) * 10.0
    df["impact_is_heuristic"] = True

    df["date"] = pd.to_datetime(df["timestamp"], utc=True) \
        .dt.tz_convert("Asia/Tehran").dt.normalize().dt.tz_localize(None)
    df["symbols"] = df["text"].map(
        lambda t: [s for s, al in SYMBOL_ALIASES.items() if any(a in t for a in al)])
    df["w"] = np.log1p(df["views"].fillna(0).clip(lower=0)) + 1.0

    df[["timestamp", "channel_name", "date", "text", "views", "sentiment",
        "impact", "impact_is_heuristic", "w"]].to_parquet(
        "data/processed/tg_events.parquet", index=False)

    # --- daily aggregation, one row per (date, symbol|MARKET)
    recs = []
    for d, sent, imp, w, syms, v in zip(df["date"], df["sentiment"], df["impact"],
                                        df["w"], df["symbols"], df["views"]):
        for k in (syms or ["MARKET"]):
            recs.append((d, k, sent, imp, w, v or 0))
    long = pd.DataFrame(recs, columns=["date", "symbol", "sent", "impact", "w", "views"])
    agg = long.groupby(["date", "symbol"]).apply(
        lambda g: pd.Series({
            "news_count": len(g),
            "news_sentiment_weighted": float((g["sent"] * g["w"]).sum() / g["w"].sum()),
            "news_impact_mean": float(g["impact"].mean()),
            "news_impact_max": float(g["impact"].max()),
            "news_views": float(g["views"].sum()),
        }), include_groups=False).reset_index()

    # --- EMBARGO: news on day T is usable from the next trading session
    sessions = pd.to_datetime(pd.read_parquet(
        "data/processed/features_stage1.parquet", columns=["session_date"]
    )["session_date"].unique())
    sessions = pd.DatetimeIndex(sorted(sessions))
    agg["usable_on"] = pd.DatetimeIndex(agg["date"]).map(
        lambda d: sessions[sessions > d][0] if (sessions > d).any() else pd.NaT)
    agg = agg.dropna(subset=["usable_on"])
    agg["impact_is_heuristic"] = True
    agg.to_parquet("data/processed/news_daily_v2.parquet", index=False)

    print(f"\nwrote tg_events.parquet ({len(df):,} messages)")
    print(f"wrote news_daily_v2.parquet ({len(agg):,} rows, "
          f"{agg['usable_on'].nunique()} usable dates)")
    print(f"impact distribution: {agg['news_impact_mean'].describe()[['min','50%','max']].round(2).to_dict()}")
    print("\ntop-3 by impact (heuristic):")
    for _, r in df.nlargest(3, "impact").iterrows():
        print(f"  [{r['date'].date()}] impact={r['impact']:.1f} sent={r['sentiment']:+.2f} "
              f"{r['text'][:150]}")


if __name__ == "__main__":
    main()
