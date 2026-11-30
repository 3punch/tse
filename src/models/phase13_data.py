"""phase13_data.py — auto-fetch global OHLCV (Binance via ccxt + yfinance FX/metals).

No local data needed. Caches to .cache/phase13/ for resumable runs.

Usage:
  python src/models/phase13_data.py --symbols BTC/USDT ETH/USDT SOL/USDT --timeframes 1d 4h
  python src/models/phase13_data.py --fx EURUSD=X GC=F
"""
import argparse
import logging
import time
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTDIR = REPO_ROOT / ".cache" / "phase13"

CRYPTO_DEFAULTS = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
FX_DEFAULTS = {"EURUSD=X": "EURUSD", "GC=F": "XAUUSD"}  # yf ticker -> leg name

logger = logging.getLogger("phase13_data")


def fetch_binance(symbol: str, timeframe: str, since: str = "2021-01-01",
                  limit: int = 1000) -> pd.DataFrame:
    """Paginate public Binance klines via ccxt (no API key)."""
    import ccxt
    ex = ccxt.binance({"enableRateLimit": True, "timeout": 30000})
    since_ms = ex.parse8601(since + "T00:00:00Z")
    all_rows = []
    while True:
        batch = ex.fetch_ohlcv(symbol, timeframe, since=since_ms, limit=limit)
        if not batch:
            break
        all_rows.extend(batch)
        since_ms = batch[-1][0] + 1
        if len(batch) < limit:
            break
        time.sleep(ex.rateLimit / 1000.0)
    df = pd.DataFrame(all_rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df["datetime"] = pd.to_datetime(df["ts"], unit="ms", utc=True).dt.tz_convert(None)
    df = df.drop_duplicates("datetime").sort_values("datetime").set_index("datetime")
    logger.info("%s %s: %d bars %s..%s", symbol, timeframe, len(df),
                df.index.min().date(), df.index.max().date())
    return df[["open", "high", "low", "close", "volume"]]


def fetch_yf(ticker: str, since: str = "2021-01-01") -> pd.DataFrame:
    """Daily OHLCV for FX/metals via yfinance."""
    import yfinance as yf
    df = yf.download(ticker, start=since, progress=False, auto_adjust=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
    logger.info("%s: %d bars %s..%s", ticker, len(df),
                df.index.min().date(), df.index.max().date())
    return df


def save(df: pd.DataFrame, name: str, outdir: Path = OUTDIR) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    p = outdir / f"ohlcv_{name}.parquet"
    df.to_parquet(p)
    return p


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", nargs="+", default=CRYPTO_DEFAULTS)
    p.add_argument("--timeframes", nargs="+", default=["1d"])
    p.add_argument("--fx", nargs="+", default=list(FX_DEFAULTS))
    p.add_argument("--since", default="2021-01-01")
    p.add_argument("--outdir", type=Path, default=OUTDIR)
    a = p.parse_args(argv)
    ok = True
    for sym in a.symbols:
        for tf in a.timeframes:
            try:
                df = fetch_binance(sym, tf, a.since)
                tag = sym.replace("/", "") + "_" + tf
                print(f"CRYPTO -> {save(df, tag, a.outdir)} ({len(df)} bars)")
            except Exception as exc:  # noqa: BLE001 - network flakes logged
                logger.error("crypto %s %s failed: %s", sym, tf, exc)
                ok = False
    for t in a.fx:
        try:
            df = fetch_yf(t, a.since)
            tag = FX_DEFAULTS.get(t, t.replace("=X", "").replace("=F", ""))
            print(f"FX/METAL -> {save(df, tag + '_1d', a.outdir)} ({len(df)} bars)")
        except Exception as exc:  # noqa: BLE001
            logger.error("fx %s failed: %s", t, exc)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
