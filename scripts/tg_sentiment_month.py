"""LLM sentiment on the two market-specific Telegram channels, one month, then correlate.

Why one month: the full four months is 6,748 messages, which is ~6 h sequentially
and still too slow. Schema-forced batching (10 headlines per request) brings it to
0.71 s/message, so one month is ~22 min.

Why these two channels: of the 33 in the corpus, only `twitter_bourse` and
`tsepress` are about the exchange. The other 31 are general news agencies, which
is why the earlier sentiment work scored war reporting.

Why correlate: the point is not to produce a sentiment column, it is to find out
whether it carries information. So the same daily aggregate is built three ways —
the old model's score, the new LLM direction — and each is correlated against
forward equal-weight returns. If the LLM number does not beat the old one, there
is no reason to spend GPU hours on the full corpus.

    python scripts/tg_sentiment_month.py --run     # label (about 22 min)
    python scripts/tg_sentiment_month.py --corr    # correlate only
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "live" / "paper.db"
OUT = ROOT / "reports" / "tg_sentiment_month.parquet"   # rewritten per --months

CHANNELS = ["twitter_bourse", "tsepress"]
MONTHS_BACK = 1      # overridden by --months
BATCH = 20           # 20 parses 20/20 at 0.63 s/msg; 16 was slower than 10
OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen3.5:4b"

SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "i": {"type": "integer"},
            "relevant": {"type": "boolean"},
            "direction": {"type": "string", "enum": ["positive", "negative", "neutral"]},
            "confidence": {"type": "number"},
        },
        "required": ["i", "relevant", "direction", "confidence"],
    },
}

SYS = ("تحلیل‌گر بورس تهران هستی. برای هر شماره دقیقاً یک شیء بده. "
       "اگر خبر به بازار سرمایه ایران مربوط نیست: relevant=false و direction=neutral. "
       "direction یعنی اثر مورد انتظار بر قیمت سهام، نه لحن خبر.")


def label_batch(texts: list[str]) -> list[dict]:
    body = "\n".join(f"{k + 1}. {t[:280]}" for k, t in enumerate(texts))
    r = requests.post(
        f"{OLLAMA}/api/chat",
        json={
            "model": MODEL, "stream": False, "format": SCHEMA, "think": False,
            "options": {"temperature": 0, "num_predict": 60 * len(texts)},
            "messages": [{"role": "system", "content": SYS},
                         {"role": "user", "content": body}],
        },
        timeout=300,
    )
    r.raise_for_status()
    try:
        d = json.loads(r.json()["message"]["content"])
    except Exception:                                             # noqa: BLE001
        return []
    return d if isinstance(d, list) else []


def run(months: int = MONTHS_BACK) -> None:
    e = pd.read_parquet(ROOT / "data/processed/tg_events.parquet",
                        columns=["timestamp", "channel_name", "date", "text",
                                 "sentiment", "impact"])
    e["date"] = pd.to_datetime(e["date"])
    two = e[e.channel_name.isin(CHANNELS)].copy()
    cut = two["date"].max() - pd.DateOffset(months=months)
    win = two[two["date"] > cut].reset_index(drop=True)
    print(f"{len(win):,} messages from {cut.date()} to {two['date'].max().date()} "
          f"({months} months, batch={BATCH})")

    rows, t0 = [], time.time()
    for start in range(0, len(win), BATCH):
        chunk = win.iloc[start:start + BATCH]
        texts = chunk["text"].fillna("").astype(str).tolist()
        got = label_batch(texts)
        by_i = {int(g.get("i", 0)): g for g in got if isinstance(g, dict)}
        for k, (_, r) in enumerate(chunk.iterrows(), start=1):
            g = by_i.get(k, {})
            rows.append({
                "channel": r["channel_name"],
                "ts": r["timestamp"],
                "date": r["date"],
                "text": str(r["text"])[:200],
                "old_sent": r["sentiment"],
                "old_impact": r["impact"],
                "relevant": bool(g.get("relevant", False)),
                "direction": g.get("direction", "neutral"),
                "confidence": float(g.get("confidence", 0.0)),
            })
        done = min(start + BATCH, len(win))
        if done % 200 == 0 or done == len(win):
            el = time.time() - t0
            print(f"  {done:5d}/{len(win)}  {el / 60:.1f} min  "
                  f"eta {el / done * (len(win) - done) / 60:.0f} min", flush=True)

    df = pd.DataFrame(rows)
    df["score"] = df.apply(
        lambda r: (1 if r["direction"] == "positive"
                   else -1 if r["direction"] == "negative" else 0)
        * r["confidence"] * (1 if r["relevant"] else 0), axis=1)
    OUT.parent.mkdir(exist_ok=True)
    df.to_parquet(OUT, index=False)
    print(f"\nsaved {len(df):,} rows -> {OUT}")
    print(f"  relevant : {df.relevant.mean():.1%}")
    print(f"  direction: {df.direction.value_counts().to_dict()}")


def _ew_returns() -> pd.Series:
    p = pd.read_parquet(ROOT / "data/processed/panel_v2.parquet",
                        columns=["session_date", "symbol", "close"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    wide = p.pivot(index="session_date", columns="symbol", values="close").sort_index()
    return wide.pct_change().mean(axis=1).dropna()


def corr() -> None:
    if not OUT.exists():
        raise SystemExit(f"{OUT} missing — run --run first")
    df = pd.read_parquet(OUT)
    df["date"] = pd.to_datetime(df["date"])

    # Daily aggregates, computed only over headlines the model called relevant.
    rel = df[df["relevant"]]
    daily = pd.DataFrame({
        "llm_score": rel.groupby(rel["date"].dt.normalize())["score"].mean(),
        "llm_pos": rel.groupby(rel["date"].dt.normalize())["direction"]
                      .apply(lambda s: (s == "positive").mean() - (s == "negative").mean()),
        "llm_n": rel.groupby(rel["date"].dt.normalize()).size(),
        "old_sent": df.groupby(df["date"].dt.normalize())["old_sent"].mean(),
        "old_impact": df.groupby(df["date"].dt.normalize())["old_impact"].mean(),
        "n": df.groupby(df["date"].dt.normalize()).size(),
    }).sort_index()

    r = _ew_returns()
    fwd = pd.DataFrame({
        f"fwd{h}": (1 + r).rolling(h).apply(np.prod, raw=True).shift(-h) - 1
        for h in (1, 3, 5)
    })
    m = daily.join(fwd, how="inner").dropna(subset=["fwd1"])

    print(f"daily observations: {len(m)}  ({m.index.min().date()} -> {m.index.max().date()})")
    print(f"headlines per day : median {m['n'].median():.0f}, "
          f"relevant median {m['llm_n'].median():.0f}")
    print()
    print(f"{'signal':14s}{'fwd1':>9s}{'fwd3':>9s}{'fwd5':>9s}{'n':>6s}")
    for col in ("llm_score", "llm_pos", "old_sent", "old_impact"):
        if col not in m:
            continue
        cs = [m[col].corr(m[f"fwd{h}"]) for h in (1, 3, 5)]
        print(f"{col:14s}" + "".join(f"{c:>9.3f}" for c in cs) + f"{len(m):>6d}")

    # Message-level view. One month of daily aggregates is only ~20 rows, which
    # cannot distinguish a real effect from noise. At message level there are
    # ~1,800 observations, at the cost of overlapping forward windows — so the
    # t-stat here is optimistic and only the sign is worth reading.
    msg = df[df["relevant"]].copy()
    msg["day"] = msg["date"].dt.normalize()
    r1 = _ew_returns()
    nxt = (1 + r1).shift(-1) - 1
    msg["fwd1"] = msg["day"].map(nxt)
    msg = msg.dropna(subset=["fwd1"])
    print(f"\nmessage level (n={len(msg):,}, overlapping windows, t is optimistic):")
    for col in ("score", "old_sent"):
        if col in msg:
            c = msg[col].corr(msg["fwd1"])
            t = c * np.sqrt(max(len(msg) - 2, 1)) / np.sqrt(max(1 - c * c, 1e-9))
            print(f"  {col:10s} corr={c:+.4f}  t={t:+.2f}")

    print("\nnote: daily correlation on ~20 observations is noise-dominated.")
    print("      treat the sign, not the magnitude, as the finding.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--corr", action="store_true")
    ap.add_argument("--months", type=int, default=MONTHS_BACK)
    args = ap.parse_args()
    if args.run:
        run(args.months)
    if args.corr:
        corr()
    if not (args.run or args.corr):
        ap.print_help()


if __name__ == "__main__":
    main()
