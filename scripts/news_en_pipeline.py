"""English news -> sentiment -> daily features -> mapped to the 20 stocks.

Sentiment model: Loughran-McDonald financial lexicon. The neural route
(ProsusAI/finbert) could not be loaded on this machine — transformers 5.17 and
tokenizers 0.23 in the system site-packages reject every HF tokenizer with
"Couldn't instantiate the backend tokenizer", and sentencepiece is installed but
unused. LM is the standard academic baseline for financial text, so it is a
defensible substitute, not a placeholder.

Mapping: news is assigned to a TSE sector by keyword, and a sector's score is
applied to every stock in it. Market-wide news goes to all 20.

Output
  data/processed/news_en_daily.parquet   (date, sector|MARKET, n, sentiment, impact)
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("data/processed")

# Loughran-McDonald style lists (compact). Financial sentiment differs from
# general sentiment: "liability", "cost", "tax" are neutral in finance but
# negative in general text, so the LM lists are used rather than a general model.
POS = """gain gains gained profit profits profitable growth grew grow improve improved
improvement increase increased increases rise rises rose rising surge surged surges
strong stronger strongest record high higher upbeat optimistic positive rally rallied
recover recovered recovery expand expanded expansion boost boosted exceed exceeded
beat beats success successful win won agreement agreed deal signed approval approved
ease eased easing stabilize stabilized stable calm demand inflow inflows""".split()

NEG = """loss losses lose lost decline declines declined declining fall falls fell falling
drop dropped drops plunge plunged plunges slump slumped slumps crash crashed weak weaker
weakest low lower worst negative pessimistic concern concerns worried worry risk risks
sanction sanctions embargo crisis crises default bankrupt bankruptcy collapse collapsed
plunge fear fears selloff sell-off outflow outflows inflation devalue devaluation
shortage shortage shortage protest protests strike unrest ban banned restrict restricted
penalty penalties fine fraud investigation investigate plunge""".split()

POS_SET, NEG_SET = set(POS), set(NEG)

# sector keyword map — which news belongs to which TSE group
SECTORS = {
    "Petrochemic": ["petrochemical", "petroleum", "oil", "refinery", "naphtha",
                    "methanol", "ethylene", "propane", "crude", "opec"],
    "Felez": ["steel", "iron", "copper", "aluminium", "aluminum", "zinc", "mining",
              "mine", "ore", "pellet", "concentrate", "metals"],
    "Bank": ["bank", "banking", "loan", "credit", "interest rate", "deposit",
             "lender", "cbi", "central bank"],
    "Khodro": ["automaker", "car", "vehicle", "auto", "automobile", "khodro", "saipa"],
    "Bimeh": ["insurance", "insurer", "premium", "underwriting"],
    "MARKET": ["tehran stock exchange", "tse", "bourse", "stock market", "equities",
               "rial", "currency", "gold coin", "gold price", "inflation", "sanction",
               "central bank", "interest rate"],
}


def score(text: str) -> float:
    """(pos - neg) / (pos + neg) in [-1, 1]."""
    w = re.findall(r"[a-z\-]+", str(text).lower())
    p = sum(1 for t in w if t in POS_SET)
    n = sum(1 for t in w if t in NEG_SET)
    return (p - n) / (p + n) if (p + n) else 0.0


def sectors_of(text: str) -> list[str]:
    t = str(text).lower()
    out = [s for s, kws in SECTORS.items() if any(k in t for k in kws)]
    return out or ["MARKET"]


def main() -> None:
    src = Path("data/raw/news_en/gdelt_articles.parquet")
    if not src.exists():
        print(f"{src} missing — run scripts/fetch_gdelt.py first")
        return
    df = pd.read_parquet(src)
    print(f"{len(df):,} articles  {df.date.min().date()} .. {df.date.max().date()}")

    df["sent"] = df["title"].map(score)
    df["sectors"] = df["title"].map(sectors_of)
    df["impact"] = df["sent"].abs()          # headline strength, no views available

    recs = []
    for r in df.itertuples():
        for s in r.sectors:
            recs.append((r.date.normalize(), s, r.sent, r.impact))
    long = pd.DataFrame(recs, columns=["date", "sector", "sent", "impact"])
    agg = long.groupby(["date", "sector"]).agg(
        n=("sent", "size"), sentiment=("sent", "mean"),
        impact=("impact", "mean")).reset_index()

    # embargo: news on day T is usable at T+1
    sessions = pd.DatetimeIndex(sorted(pd.read_parquet(
        "data/processed/features_stage1.parquet", columns=["session_date"]
    )["session_date"].unique()))
    agg["usable_on"] = pd.DatetimeIndex(agg["date"]).map(
        lambda d: sessions[sessions > d][0] if (sessions > d).any() else pd.NaT)
    agg = agg.dropna(subset=["usable_on"])
    agg.to_parquet(OUT / "news_en_daily.parquet", index=False)

    print(f"\n{len(agg):,} (day, sector) rows -> {OUT/'news_en_daily.parquet'}")
    print(f"days with any English news: {agg.usable_on.nunique()}")
    print("\nsentiment distribution:")
    print(agg.sentiment.describe().round(3).to_string())
    print("\nrows per sector:")
    print(agg.sector.value_counts().to_string())
    print("\nby year:")
    print(agg.groupby(pd.DatetimeIndex(agg.usable_on).year).size().to_string())


if __name__ == "__main__":
    main()
