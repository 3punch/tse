"""Display-only GOLD/USD instruments alongside exchange symbols.

They are not TSETMC instruments: no order book, shareholders, corporate
actions or trading gate. They reuse the same chart, indicator and news views
so the dashboard treats them like any other tracked instrument.
"""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import pandas as pd

from live import db, profiles, symbols
from live.config import BENCHMARKS, ROOT

FILES = {
    "GOLD": ROOT / "data" / "raw" / "tgju" / "geram18.parquet",
    "USD": ROOT / "data" / "raw" / "tgju" / "price_dollar_rl.parquet",
}
FALLBACK = {
    "GOLD": (ROOT / "data" / "raw" / "gold_daily.csv", "gold_irr"),
    "USD": (ROOT / "data" / "raw" / "usd_daily.csv", "usd_irr"),
}


@lru_cache(maxsize=2)
def _series(sym: str) -> pd.DataFrame:
    # A writable runtime copy is preferred: the packaged data/ tree is mounted
    # read-only in Docker, while the refresh daemon writes newer closes here.
    from live.config import ROOT
    rt = ROOT / "runtime_config" / "tgju" / Path(FILES[sym]).name
    path = rt if rt.exists() else FILES[sym]
    if path.exists():
        df = pd.read_parquet(path).reset_index()
        if "date" not in df.columns:
            df = df.rename(columns={df.columns[0]: "date"})
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        close = pd.to_numeric(df["close"], errors="coerce")
    else:
        path, col = FALLBACK[sym]
        df = pd.read_csv(path, parse_dates=["date"]).sort_values("date")
        close = pd.to_numeric(df[col], errors="coerce")
    out = pd.DataFrame({"date": df["date"], "close": close}).dropna()
    out["open"] = out["close"].shift(1).fillna(out["close"])
    out["high"] = out[["open", "close"]].max(axis=1)
    out["low"] = out[["open", "close"]].min(axis=1)
    out["px"] = out["close"]
    out["volume"] = 0
    return out.reset_index(drop=True)


def candles(sym: str, limit: int = 400) -> list[dict]:
    rows = _series(sym).tail(max(20, min(1500, int(limit))))
    out = []
    for r in rows.itertuples(index=False):
        d = str(r.date.date())
        out.append({"date": d, "open": r.open, "high": r.high, "low": r.low,
                    "close": r.close, "px": r.px, "volume": r.volume,
                    "trade_count": 0, "value": 0})
    return out


def quote(sym: str) -> dict:
    s = _series(sym)
    last = float(s["close"].iloc[-1])
    ref = float(s["close"].iloc[-2]) if len(s) > 1 else last
    return {"last": last, "close": last, "ref": ref,
            "change_pct": (last / ref - 1) if ref else None,
            "volume": 0, "trade_count": 0,
            "trade_date": str(s["date"].iloc[-1].date()).replace("-", "")}


def detail(sym: str, candles_n: int = 400, min_confidence: float = 0.0) -> dict:
    if sym not in BENCHMARKS:
        return {}
    with db.connect() as con:
        news = symbols.headlines_for(con, sym, limit=60,
                                     min_confidence=min_confidence)
    return {
        "symbol": sym, "name": profiles.get(sym).get("name", sym),
        "profile": profiles.get(sym), "is_benchmark": True,
        "ins_code": f"benchmark:{sym}", "quote": quote(sym),
        "tradability": "benchmark", "halted": False, "halt_note": "",
        "candles": candles(sym, candles_n), "news": news,
        "news_strict": sum(1 for n in news if (n.get("confidence") or 0) >= 0.55),
        "news_weak": sum(1 for n in news if (n.get("confidence") or 0) < 0.55),
        "exchange_events": [], "decisions": [], "score": None,
        "coverage": {"candles": len(_series(sym)), "news_headlines": len(news),
                     "exchange_events": 0, "decisions": 0},
        "attribution_note": (
            "طلا و دلار ابزار بورسی نیستند؛ فقط برای رصد و مقایسه نمایش "
            "داده می شوند و وارد رتبه بندی یا تصمیم نمی شوند."),
    }


def indicators(sym: str, days: int = 90) -> dict:
    """Same response shape as /api/bourse/indicators for a benchmark series."""
    if sym not in BENCHMARKS:
        return {"ok": False, "error": "unknown benchmark", "items": []}
    s = _series(sym).tail(max(30, min(180, int(days)))).reset_index(drop=True)
    close = s["close"]
    sma = close.rolling(20, min_periods=1).mean()
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, math.nan)
    rsi = 100 - 100 / (1 + rs)
    rsi = rsi.fillna(100).where(loss != 0, 100.0)
    sd = close.rolling(20, min_periods=1).std().fillna(0)
    items = []
    for i, r in enumerate(s.itertuples(index=False)):
        val = lambda x: (round(float(x), 4) if pd.notna(x) and math.isfinite(float(x)) else None)
        items.append({"date": str(r.date.date()), "close": val(r.close),
                      "sma20": val(sma.iloc[i]), "rsi14": val(rsi.iloc[i]),
                      "macd": val(macd.iloc[i]),
                      "bb_upper": val(sma.iloc[i] + 2 * sd.iloc[i]),
                      "bb_lower": val(sma.iloc[i] - 2 * sd.iloc[i])})
    last = items[-1]
    return {"ok": True, "view": "indicators", "symbol": sym, "items": items,
            "summary": {k: last[k] for k in
                        ("close", "sma20", "rsi14", "macd")}, "error": ""}
