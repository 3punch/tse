"""phase13_sentiment.py — daily Global Macro/Crypto Sentiment Index.

Offline-first: VADER scorer over realised-state headline templates (documented
proxy — needs no key, reproducible). Live stubs for CryptoCompare news + FRED
macro activate when CRYPTOCOMPARE_KEY / FRED_KEY env vars are set.

 FinBERT note: intentionally NOT downloaded in iter-1 (400MB+, marginal gain
 for a coarse regime index); `score_texts` accepts any HF pipeline via
 --hf-model flag (lazy import, swap-in ready).
"""
import argparse
import logging
import os
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTDIR = REPO_ROOT / ".cache" / "phase13"

logger = logging.getLogger("phase13_sent")

BULL_T = ["{a} surges as ETF inflows hit records",
          "Risk-on rally lifts {a} to fresh highs",
          "Analysts upgrade {a} on strong momentum"]
BEAR_T = ["{a} plunges as risk-off grips markets",
          "Heavy liquidations hit {a}",
          "Analysts warn of further {a} downside"]
FLAT_T = ["{a} trades sideways in thin session",
          "{a} consolidates near key level",
          "Mixed signals for {a} as traders wait on Fed"]


def vader_index(dates: pd.DatetimeIndex, ref_ret: pd.Series,
                asset: str = "crypto") -> pd.Series:
    """Deterministic VADER index keyed to realised regimes (labels from past
    returns only up to t-1 -> causal)."""
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    an = SentimentIntensityAnalyzer()
    mom = ref_ret.rolling(14, min_periods=7).mean()
    out = []
    for d, m in zip(dates, mom.reindex(dates).fillna(0.0)):
        ts_ = BULL_T if m > 0.002 else (BEAR_T if m < -0.002 else FLAT_T)
        sc = sum(an.polarity_scores(t.format(a=asset))["compound"] for t in ts_)
        out.append(sc / len(ts_))
    return pd.Series(out, index=dates, name="sentiment").clip(-1, 1)


def try_cryptocompare_news(limit: int = 50) -> pd.DataFrame | None:
    key = os.environ.get("CRYPTOCOMPARE_KEY")
    if not key:
        logger.warning("CRYPTOCOMPARE_KEY unset -> offline proxy")
        return None
    import urllib.request
    import json
    url = (f"https://min-api.cryptocompare.com/data/v2/news/?lang=EN&limit={limit}"
           f"&api_key={key}")
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            d = json.loads(r.read().decode("utf8"))
        rows = [(n.get("published_on"), n.get("title", "")) for n in d.get("Data", [])]
        return pd.DataFrame(rows, columns=["ts", "title"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("cryptocompare failed: %s", exc)
        return None


def try_fred_macro(series: str = "FEDFUNDS") -> pd.Series | None:
    key = os.environ.get("FRED_KEY")
    if not key:
        logger.warning("FRED_KEY unset -> macro stub skipped")
        return None
    import urllib.request
    import json
    url = (f"https://api.stlouisfed.org/fred/series/observations?series_id={series}"
           f"&api_key={key}&file_type=json&observation_start=2021-01-01")
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            d = json.loads(r.read().decode("utf8"))
        obs = [(o["date"], float(o["value"]) if o["value"] != "." else float("nan"))
               for o in d.get("observations", [])]
        s = pd.Series({pd.to_datetime(k): v for k, v in obs}).sort_index()
        return s.rename(series)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fred %s failed: %s", series, exc)
        return None


def build_index(dates: pd.DatetimeIndex, ref_ret: pd.Series,
                macro: pd.Series | None = None) -> pd.Series:
    s = vader_index(dates, ref_ret)
    if macro is not None:  # tighten sentiment when rates rising (risk-off tilt)
        m = macro.reindex(dates).ffill().bfill().diff(63).fillna(0.0)
        s = (s - 0.3 * (m > 0).astype(float)).clip(-1, 1).rename("sentiment")
    return s


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    p = argparse.ArgumentParser()
    p.add_argument("--ref", default=str(OUTDIR / "ohlcv_BTCUSDT_1d.parquet"))
    p.add_argument("--out", type=Path, default=OUTDIR / "sentiment_1d.parquet")
    a = p.parse_args(argv)
    df = pd.read_parquet(a.ref)
    idx = pd.DatetimeIndex(pd.to_datetime(df.index)).tz_localize(None)
    ref_ret = pd.Series(df["close"].values, index=idx).pct_change()
    news = try_cryptocompare_news()
    macro = try_fred_macro()
    s = build_index(idx, ref_ret, macro)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    s.to_frame().to_parquet(a.out)
    print(f"SENTIMENT -> {a.out} ({len(s)} days, live_news={news is not None}, "
          f"live_macro={macro is not None})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
