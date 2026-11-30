"""fetch_real_legs.py — download REAL daily GOLD (TSE gold ETF via TSETMC/pytse_client)
+ REAL daily USD/IRR (bonbast-sourced rial-exchange-rates-archive) into date,close CSVs.

Outputs (defaults):
  .cache/phase12/gold_real.csv   (date,close) — real TSE gold fund daily close
  .cache/phase12/usd_real.csv    (date,close) — real free-market USD/IRR daily close

Usage:
  python src/models/fetch_real_legs.py [--gold-symbol عیار] [--years 2021 2022 2023 2024 2025 2026]
"""
import argparse
import logging
import sys
import time
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTDIR = REPO_ROOT / ".cache" / "phase12"
GOLD_CANDIDATES = ["عیار", "طلا", "کهربا", "مثقال", "زر", "گنج"]

logger = logging.getLogger("fetch_real_legs")


def fetch_gold_tsetmc(symbol: str, tries: int = 3) -> pd.DataFrame | None:
    """Fetch daily history for a TSE gold ETF via pytse_client Ticker.history."""
    from pytse_client import Ticker
    last_exc = None
    for k in range(tries):
        try:
            t = Ticker(symbol)
            h = t.history  # pandas DataFrame, cached by pytse_client
            if h is None or len(h) == 0:
                raise RuntimeError("empty history")
            df = h.copy()
            # pytse history columns: date + OHLCV; normalise to date,close
            date_col = next((c for c in ("date", "Date", "datetime", "DateTime", "j_date")
                             if c in df.columns), df.columns[0])
            close_col = next((c for c in ("close", "Close", "adj_close", "AdjClose",
                                          "final", "pl", "Last", "last_price")
                              if c in df.columns), None)
            if close_col is None:
                # numeric heuristic: second-to-last numeric column
                nums = df.select_dtypes("number").columns.tolist()
                close_col = nums[-1] if nums else None
            if close_col is None:
                raise RuntimeError(f"no close col in {df.columns.tolist()}")
            out = pd.DataFrame({
                "date": pd.to_datetime(df[date_col]),
                "close": pd.to_numeric(df[close_col], errors="coerce"),
            }).dropna().sort_values("date")
            out = out[out["close"] > 0]
            logger.info("TSETMC %s: %d bars %s..%s", symbol, len(out),
                        out["date"].min().date(), out["date"].max().date())
            return out
        except Exception as exc:  # noqa: BLE001 - network flakiness expected
            last_exc = exc
            logger.warning("gold fetch %s try %d failed: %s", symbol, k + 1, exc)
            time.sleep(5 * (k + 1))
    logger.error("gold fetch %s failed after %d tries: %s", symbol, tries, last_exc)
    return None


def fetch_usd_archive(years) -> pd.DataFrame | None:
    """Fetch daily free-market USD (Toman) from rial-exchange-rates-archive (bonbast)."""
    import json
    import urllib.request
    frames = []
    for y in years:
        url = (f"https://raw.githubusercontent.com/SamadiPour/"
               f"rial-exchange-rates-archive/main/gregorian/{y}/full")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tse/12"})
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf8"))
            rows = []
            for k, v in d.items():
                try:
                    px = v["usd"]["sell"]
                    rows.append((pd.to_datetime(k), float(px) * 10.0))  # Toman->Rial
                except (KeyError, TypeError, ValueError):
                    continue
            f = pd.DataFrame(rows, columns=["date", "close"]).sort_values("date")
            logger.info("USD archive %d: %d days", y, len(f))
            frames.append(f)
        except Exception as exc:  # noqa: BLE001
            logger.warning("USD archive %d failed: %s", y, exc)
    if not frames:
        return None
    out = pd.concat(frames).drop_duplicates("date").sort_values("date")
    out = out[out["close"] > 0].reset_index(drop=True)
    logger.info("USD total: %d days %s..%s", len(out),
                out["date"].min().date(), out["date"].max().date())
    return out


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    p = argparse.ArgumentParser()
    p.add_argument("--gold-symbol", default="عیار")
    p.add_argument("--years", type=int, nargs="+",
                   default=[2021, 2022, 2023, 2024, 2025, 2026])
    p.add_argument("--outdir", type=Path, default=OUTDIR)
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    ok = True

    # --- GOLD: requested symbol, then fallbacks ---
    gold = fetch_gold_tsetmc(a.gold_symbol)
    if gold is None:
        for sym in GOLD_CANDIDATES:
            if sym == a.gold_symbol:
                continue
            logger.info("trying gold fallback symbol %s", sym)
            gold = fetch_gold_tsetmc(sym, tries=2)
            if gold is not None:
                logger.info("gold fallback %s OK", sym)
                break
    if gold is not None:
        gp = a.outdir / "gold_real.csv"
        gold.to_csv(gp, index=False)
        print(f"REAL GOLD -> {gp} ({len(gold)} bars)")
    else:
        print("GOLD FETCH FAILED (all symbols)"); ok = False

    # --- USD ---
    usd = fetch_usd_archive(a.years)
    if usd is not None:
        up = a.outdir / "usd_real.csv"
        usd.to_csv(up, index=False)
        print(f"REAL USD -> {up} ({len(usd)} days)")
    else:
        print("USD FETCH FAILED"); ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
