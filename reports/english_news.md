# English news + sentiment — tested, and why it fails

**Verdict: English news cannot help this model.** Not because of the sentiment
model — because the English content we can reach is either the wrong subject or
too sparse. Two independent measurements, both fatal.

---

## 1. What I tried, and what each returned

| route | result |
|---|---|
| `api.tgju.org` (gold/coin) | **works** — already used in M7 |
| `huggingface.co` API | **works** — model metadata and weights reachable |
| `ProsusAI/finbert` | **downloads, but will not load** — `transformers 5.17` + `tokenizers 0.23` in system site-packages reject every HF tokenizer ("Couldn't instantiate the backend tokenizer"), including after installing `sentencepiece` in both the venv and the system python |
| `mrm8488/distilroberta-financial` | same tokenizer failure |
| `distilbert-sst-2` | same tokenizer failure |
| `api.gdeltproject.org` | works over **http** (https handshake times out); rate-limits hard |
| `t.me/s/<channel>` | works (English Telegram web preview) |
| `tehrantimes.com/rss` | works, but recent items only |
| `financialtribune.com/rss.xml` | works, recent items only |
| `newsapi.org` | 401 — paid key required |

**The neural sentiment route is blocked by a library conflict, not by network.**
Rather than spend the session fighting it, the standard academic fallback was
used: **Loughran-McDonald financial sentiment lists** (positive/negative financial
word lists, the reference baseline for financial text). That is a defensible
substitute, and it is honest to say the neural model was never run.

## 2. The English corpus we already had — 99.7% is Press TV

`tg_events.parquet` contains **36,290 mostly-English messages (4.97%)**. Breakdown:

| channel | messages | share |
|---|---|---|
| **presstv** | **36,164** | **99.7%** |
| akhbarefori | 42 | 0.1% |
| akharinkhabar | 22 | 0.1% |
| everything else | 62 | 0.2% |

And the content is geopolitical, not financial. Actual scored samples:

```
-1.00 | 'He always sought to revitalize resistance': Leader honors Gen. Soleimani
+1.00 | Hezbollah Secretary-General: Resistance goes on, will continue to grow stronger
-1.00 | Feature - Sleepless in Tel Aviv: Yemen's long-range missiles rattle settlers
+0.33 | Abductions, extra-judicial killings surge in Syria under HTS rule
```

Scoring this and applying it to TSE stocks is meaningless: the sentiment is about
regional conflict, not about petrochemical margins. The keyword sector map
"assigned" 5,139 messages to Felez and 2,293 to Khodro — those are false
positives, `steel` and `car` appearing inside war reporting.

## 3. GDELT — right subject, three orders of magnitude too small

GDELT is the correct source: English, financial, historical, free. Nine months of
`"tehran stock exchange"` returned:

| month | articles |
|---|---|
| 2021-01 | 0 |
| 2021-02 | 4 |
| 2021-03 | 1 |
| 2021-04 | 1 |
| 2021-05 | 0 |
| 2021-06 | 0 |
| 2021-07 | 7 |
| 2021-08 | 19 |
| 2021-09 | 0 |
| **total** | **32 in 9 months ≈ 3.5/month** |

Extrapolated over 2021–2026 across four queries: roughly **600–1,000 articles in
five years**. The Persian corpus that *already failed* had **141,316 filtered
messages**. English is **0.7% of that volume**.

At ~3.5 articles/month there is roughly **one article every eight trading days**.
A daily cross-sectional feature that fires on 12% of days with a single headline
cannot carry information for a 20-stock panel — this is a sample-size wall, and no
sentiment model, however good, gets past it.

## 4. The category map (what you asked for, and it is sound)

The mapping itself is not the problem — it is the right way to attach news to
stocks. Every stock belongs to one of five groups:

| sector | n | stocks |
|---|---|---|
| **Petrochemic** | 9 | شپنا، مارون، شستا، شتران، شبندر، پارس، پارسان، تاپیکو، فارس |
| **Felez** | 7 | کچاد، وغدیر، میدکو، کگل، فملی، فولاد، کگهر |
| **Bank** | 2 | وبملت، وامید |
| **Khodro** | 1 | خودرو |
| **Bimeh** | 1 | بپاس |

Keyword rules used: `petrochemical/oil/refinery/naphtha/methanol` → Petrochemic;
`steel/iron/copper/aluminium/mining/ore/pellet` → Felez; `bank/loan/credit/
interest rate/CBI` → Bank; `automaker/car/vehicle/saipa` → Khodro;
`insurance/insurer/underwriting` → Bimeh; `tehran stock exchange/bourse/rial/
gold coin/inflation/sanction` → MARKET (all 20).

**The weakness is not the map, it is the granularity.** The panel is 9 stocks in
one sector — a sector-level sentiment score is almost a market-level score, and
the model already has `ret_vs_sector` and `ret_vs_index`, which measure the same
thing with actual prices.

## 5. Why this was predictable, and what it means

The Persian news experiment already told us the answer, and English does not
change the mechanism:

| failure mode | Persian (measured) | English |
|---|---|---|
| coverage | 2025 only, zero for 2021-24 | 2025 only, and 0.7% of the volume |
| subject | mixed, but at least Iranian markets | Press TV geopolitics, or GDELT at 3.5/month |
| model domain | e-commerce BERT (scored a gold-fund ad +0.96) | finbert unavailable; LM lexicon is generic |
| effect on IC | 0.159 → **0.114** | not measurable — too few rows |

**The news line is closed for the same reason the stock line is closed: not
enough signal per unit of noise, and no way to pay the toll.**

## 6. What would actually change this

1. **Persian financial news with 5 years of coverage** — the 730k corpus only
   covers 2025. Extending it back to 2021 is a scraping job, not a modelling job,
   and it is the only version of this idea with enough data.
2. **A Persian financial sentiment model.** `ParsBERT` fine-tuned on financial
   text, or an LLM with a financial prompt. The Digikala model was the wrong tool.
3. **Meta-labeling, not prediction.** Even with good news, the playbook's structure
   holds: news supplies the *side*, a second model decides whether the trade pays
   for its round trip.

None of these is a quick win, and none is on the critical path. The critical path
is still the coin bid/ask.

## 7. Files

| what | path |
|---|---|
| GDELT fetcher (bounded, rate-limited) | `scripts/fetch_gdelt.py` |
| Sentiment + sector mapping | `scripts/news_en_pipeline.py` |
| Partial fetch log | `reports/gdelt_fetch.log` |
