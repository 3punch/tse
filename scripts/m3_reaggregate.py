"""Re-aggregate the M3 news with the market keyword filter.

m3_news.py scores every message (730k) so sentiment is available for the whole
corpus; this step applies the "as before" keyword gate at aggregation time, so
the daily features are built only from market-relevant text, and re-applies the
T+1 embargo.

Output: data/processed/news_daily_v2.parquet (overwritten)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from m3_news import SYMBOL_ALIASES  # noqa: E402

KEYWORDS = ["تحریم", "دلار", "طلا", "کدال", "سکه", "بورس", "شاخص", "بهره",
            "برجام", "مذاکره", "ارز", "صف خرید", "صف فروش"]


def main() -> None:
    ev = pd.read_parquet("data/processed/tg_events.parquet")
    print(f"messages: {len(ev):,}")
    mask = np.zeros(len(ev), dtype=bool)
    for kw in KEYWORDS:
        mask |= ev["text"].str.contains(kw, regex=False).to_numpy()
    ev = ev[mask]
    print(f"after keyword gate: {len(ev):,} ({mask.mean():.1%})")
    ev["symbols"] = ev["text"].map(
        lambda t: [s for s, al in SYMBOL_ALIASES.items() if any(a in t for a in al)])

    recs = []
    for d, sent, imp, w, syms, v in zip(ev["date"], ev["sentiment"], ev["impact"],
                                        ev["w"], ev["symbols"], ev["views"]):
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

    sessions = pd.to_datetime(pd.read_parquet(
        "data/processed/features_stage1.parquet", columns=["session_date"]
    )["session_date"].unique())
    sessions = pd.DatetimeIndex(sorted(sessions))
    agg["usable_on"] = pd.DatetimeIndex(agg["date"]).map(
        lambda d: sessions[sessions > d][0] if (sessions > d).any() else pd.NaT)
    agg = agg.dropna(subset=["usable_on"])
    agg["impact_is_heuristic"] = True
    agg.to_parquet("data/processed/news_daily_v2.parquet", index=False)
    print(f"wrote news_daily_v2.parquet: {len(agg):,} rows, "
          f"{agg['usable_on'].nunique()} usable sessions")
    print(f"impact mean {agg['news_impact_mean'].mean():.2f}, "
          f"sentiment mean {agg['news_sentiment_weighted'].mean():+.3f}")


if __name__ == "__main__":
    main()
